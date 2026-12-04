"""Exercises the WebSocket <-> Live bridge with a fake Gemini session (no network, no credits)."""
import asyncio
import json
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient
from google.genai import types

from app import live
from app.main import app
from app.store import store


class FakeSession:
    def __init__(self):
        self.sent_audio = 0
        self.sent_video = 0
        self.client_content = []
        self.tool_responses = []
        self._queue = asyncio.Queue()
        script = [
            types.LiveServerMessage(server_content=types.LiveServerContent(
                input_transcription=types.Transcription(text="Bhaiya ye Oncavia ka pack, lot OX2291 serial 5H7Q88K2"))),
            types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[types.FunctionCall(
                id="c1", name="verify_pack",
                args={"product_name": "Oncavia", "lot": "OX2291", "serial": "5H7Q88K2", "city": "Aminabad, Lucknow",
                      "read_confidence": "high"})])),
            types.LiveServerMessage(server_content=types.LiveServerContent(model_turn=types.Content(
                role="model", parts=[types.Part(inline_data=types.Blob(data=b"\x00\x01" * 2400, mime_type="audio/pcm"))]))),
            types.LiveServerMessage(server_content=types.LiveServerContent(
                output_transcription=types.Transcription(text="Ye pack suspect hai."))),
            types.LiveServerMessage(server_content=types.LiveServerContent(interrupted=True)),
            types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True)),
        ]
        for m in script:
            self._queue.put_nowait(m)

    async def send_realtime_input(self, audio=None, video=None, **kw):
        if audio is not None:
            self.sent_audio += len(audio.data)
        if video is not None:
            self.sent_video += 1

    async def send_client_content(self, turns=None, turn_complete=True):
        self.client_content.append(turns)

    async def send_tool_response(self, function_responses):
        self.tool_responses.extend(function_responses)

    async def receive(self):
        while not self._queue.empty():
            yield await self._queue.get()
        await asyncio.sleep(0.05)


class FakeClient:
    def __init__(self, session):
        self.session = session

        class _Live:
            @asynccontextmanager
            async def connect(_self, model, config):
                assert config.tools and config.system_instruction
                yield session

        class _Aio:
            live = _Live()

        self.aio = _Aio()


def test_bridge_runs_tool_and_streams_audio(monkeypatch):
    store.reset()
    fake = FakeSession()
    monkeypatch.setattr(live, "get_client", lambda: FakeClient(fake))
    client = TestClient(app)
    with client.websocket_connect("/ws/live?city=Aminabad,%20Lucknow") as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_bytes(b"\x00\x00" * 1600)
        ws.send_text(json.dumps({"type": "qr", "raw": "(01)08901234567012(10)OX2291(21)5H7Q88K2"}))
        seen, audio = [], 0
        for _ in range(30):
            msg = ws.receive()
            if msg.get("bytes"):
                audio += len(msg["bytes"])
                continue
            obj = json.loads(msg["text"])
            seen.append(obj["type"])
            if "turn_complete" in seen and "qr_parsed" in seen:
                break
        ws.send_text(json.dumps({"type": "stop"}))
    assert "verdict" in seen and "tool" in seen and "latency" in seen and "interrupted" in seen
    assert "qr_parsed" in seen
    assert audio == 4800
    assert fake.tool_responses and fake.tool_responses[0].name == "verify_pack"
    assert fake.tool_responses[0].response["result"]["verdict"] == "SUSPECT"
    assert fake.sent_audio == 3200
    assert fake.client_content, "QR scan should be injected into the session"
