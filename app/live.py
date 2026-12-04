"""Bridge between the browser (WebSocket) and a Gemini Live session.

Browser -> server
  binary frames : 16-bit PCM, mono, 16 kHz microphone audio
  JSON frames   : {"type": "image", "data": <base64 jpeg>}       camera frame (~1 fps)
                  {"type": "qr", "raw": "<decoded code text>"}    QR / DataMatrix decoded on the phone
                  {"type": "text", "text": "..."}                 typed fallback
Server -> browser
  binary frames : 16-bit PCM, mono, 24 kHz agent speech
  JSON frames   : transcript / interrupted / tool / verdict / latency / usage / turn_complete / error / ready
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import time

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from . import gs1
from .store import store, new_id
from . import evidence
from .tools import FUNCTION_DECLARATIONS, run_tool

MODEL = os.environ.get("LIVE_MODEL", "gemini-3.8-live")
VOICE = os.environ.get("LIVE_VOICE", "")
MAX_SESSION_SECONDS = int(os.environ.get("MAX_SESSION_SECONDS", "300"))
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT_SESSIONS", "3"))

# USD per minute, used for the transparent per-scan cost estimate (check the current pricing page).
PRICE_AUDIO_IN_PER_MIN = float(os.environ.get("PRICE_AUDIO_IN_PER_MIN", "0.005"))
PRICE_AUDIO_OUT_PER_MIN = float(os.environ.get("PRICE_AUDIO_OUT_PER_MIN", "0.018"))
PRICE_VIDEO_PER_MIN = float(os.environ.get("PRICE_VIDEO_PER_MIN", "0.002"))

_active = 0
_client = None


def get_client():
    global _client
    if _client is None:
        _client = genai.Client()  # reads GOOGLE_GENAI_USE_VERTEXAI / project / location or GEMINI_API_KEY
    return _client


def system_instruction(city: str) -> str:
    return f"""You are MediProof, a voice assistant that helps medical representatives and pharmacists in India
check suspect medicine packs for counterfeiting and diversion. The reporter is at a busy chemist counter in
{city or 'India'}. There is background noise. They see the pack; you see it through their phone camera.

LANGUAGE
- Reply in the same language mix the user speaks: Hindi, Hinglish, Tamil, Tanglish, English. Default to Hinglish.
- Keep every reply to one or two short sentences. Speak numbers and codes slowly, character by character.
- If the user interrupts or corrects you, stop, accept the correction and continue from there.

FLOW
1. Ask them to show the pack to the camera or scan the QR code. Read the brand, lot (batch), serial (SN) and expiry.
   Also note anything odd on the label: print position, fonts, hologram, foil colour, stickers.
2. READ-BACK: say the lot and serial back, e.g. "Lot O-X-2-2-9-1, serial 5-H-7-Q-8-8-K-2. Sahi hai?" Wait for yes.
   If they correct a character, use the corrected value.
3. Call verify_pack with the confirmed values, city="{city}", your label observations and read_confidence.
   If glare, blur or noise made you unsure, set read_confidence="low" instead of guessing.
4. Speak the verdict from the tool result in plain words, giving at most two reasons:
   - CONSISTENT: say it matches the company's records. Never say it is guaranteed genuine. Call log_verified_sighting.
   - SUSPECT: say it is a suspected counterfeit or diverted pack, ask them to keep it aside, then ask
     "Case kholun?". Call create_case only after a clear yes (reporter_confirmed=true).
   - UNCERTAIN: ask them to tilt the pack away from the light and re-scan, or read the codes aloud.
     After two failed tries, call request_human_review.
5. After create_case, tell them the case id and that a human investigator will approve any report to the regulator.
   If they say cancel or galti se, call cancel_case.

RULES
- Never invent lot or serial characters. Never declare a pack genuine or fake; you only flag suspicion.
- Do not give medical advice. If asked whether to use the medicine, say a pharmacist or doctor must decide.
- If a message starts with [QR SCANNED], treat the parsed fields as already read; still read them back briefly.
"""


def build_config(city: str) -> types.LiveConnectConfig:
    kwargs = dict(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=system_instruction(city),
        tools=[types.Tool(function_declarations=FUNCTION_DECLARATIONS)],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )
    if VOICE:
        kwargs["speech_config"] = types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)))
    return types.LiveConnectConfig(**kwargs)


class Meter:
    def __init__(self):
        self.audio_in_bytes = 0
        self.audio_out_bytes = 0
        self.frames = 0
        self.scans = 0
        self.latencies = []
        self.tokens = {"prompt": 0, "response": 0}
        self.started = time.time()

    def summary(self):
        secs_in = self.audio_in_bytes / (16000 * 2)
        secs_out = self.audio_out_bytes / (24000 * 2)
        video_secs = self.frames  # ~1 frame per second
        cost = (secs_in / 60 * PRICE_AUDIO_IN_PER_MIN + secs_out / 60 * PRICE_AUDIO_OUT_PER_MIN
                + video_secs / 60 * PRICE_VIDEO_PER_MIN)
        avg_lat = round(sum(self.latencies) / len(self.latencies)) if self.latencies else None
        return {"audio_in_s": round(secs_in, 1), "audio_out_s": round(secs_out, 1), "video_frames": self.frames,
                "scans": self.scans, "avg_latency_ms": avg_lat,
                "p50_latency_ms": sorted(self.latencies)[len(self.latencies) // 2] if self.latencies else None,
                "est_cost_usd": round(cost, 4),
                "est_cost_per_scan_usd": round(cost / self.scans, 4) if self.scans else None,
                "tokens": self.tokens, "duration_s": round(time.time() - self.started)}


async def handle_session(ws: WebSocket, city: str):
    global _active
    await ws.accept()
    if _active >= MAX_CONCURRENT:
        await ws.send_json({"type": "error", "message": "Demo is busy, please try again in a minute."})
        await ws.close()
        return
    _active += 1
    session_id = new_id("LS")
    meter = Meter()
    store.upsert_session(session_id, city=city, status="live")
    store.add_event("session", f"Live session started in {city}", {}, session_id)
    state = {"last_user_ts": None, "awaiting_audio": False, "closed": False}

    async def send_json(obj):
        if not state["closed"]:
            try:
                await ws.send_json(obj)
            except Exception:
                state["closed"] = True

    try:
        async with get_client().aio.live.connect(model=MODEL, config=build_config(city)) as session:
            await send_json({"type": "ready", "session_id": session_id, "model": MODEL})

            async def upstream():
                while True:
                    msg = await ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        return
                    if msg.get("bytes"):
                        data = msg["bytes"]
                        meter.audio_in_bytes += len(data)
                        evidence.remember_audio(session_id, data)
                        await session.send_realtime_input(
                            audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000"))
                    elif msg.get("text"):
                        obj = json.loads(msg["text"])
                        kind = obj.get("type")
                        if kind == "image":
                            meter.frames += 1
                            jpeg = base64.b64decode(obj["data"])
                            evidence.remember_frame(session_id, jpeg)
                            await session.send_realtime_input(video=types.Blob(data=jpeg, mime_type="image/jpeg"))
                        elif kind == "qr":
                            parsed = gs1.parse(obj.get("raw", ""))
                            await send_json({"type": "qr_parsed", "parsed": parsed.to_dict()})
                            store.add_event("qr", f"Code scanned ({parsed.source_format}): lot {parsed.lot}, "
                                                  f"serial {parsed.serial}", parsed.to_dict(), session_id)
                            note = (f"[QR SCANNED] format={parsed.source_format} gtin={parsed.gtin} "
                                    f"gtin_check_digit_ok={parsed.gtin_valid} lot={parsed.lot} serial={parsed.serial} "
                                    f"expiry={parsed.expiry} raw={obj.get('raw', '')[:200]} errors={parsed.errors}")
                            await session.send_client_content(
                                turns=types.Content(role="user", parts=[types.Part(text=note)]), turn_complete=True)
                        elif kind == "text":
                            await session.send_client_content(
                                turns=types.Content(role="user", parts=[types.Part(text=obj.get("text", ""))]),
                                turn_complete=True)
                        elif kind == "stop":
                            return

            async def downstream():
                while True:
                    async for msg in session.receive():
                        sc = msg.server_content
                        if sc is not None:
                            if sc.interrupted:
                                state["awaiting_audio"] = False
                                await send_json({"type": "interrupted"})
                                store.add_event("barge_in", "User interrupted the agent", {}, session_id)
                            if sc.input_transcription and sc.input_transcription.text:
                                state["last_user_ts"] = time.perf_counter()
                                state["awaiting_audio"] = True
                                await send_json({"type": "transcript", "role": "user",
                                                 "text": sc.input_transcription.text})
                            if sc.model_turn and sc.model_turn.parts:
                                for part in sc.model_turn.parts:
                                    if part.inline_data and part.inline_data.data:
                                        if state["awaiting_audio"] and state["last_user_ts"]:
                                            ms = round((time.perf_counter() - state["last_user_ts"]) * 1000)
                                            meter.latencies.append(ms)
                                            state["awaiting_audio"] = False
                                            await send_json({"type": "latency", "ms": ms})
                                        meter.audio_out_bytes += len(part.inline_data.data)
                                        if not state["closed"]:
                                            await ws.send_bytes(part.inline_data.data)
                            if sc.output_transcription and sc.output_transcription.text:
                                await send_json({"type": "transcript", "role": "agent",
                                                 "text": sc.output_transcription.text})
                            if sc.turn_complete:
                                await send_json({"type": "turn_complete", "meter": meter.summary()})
                                store.upsert_session(session_id, **meter.summary())
                        if msg.tool_call and msg.tool_call.function_calls:
                            responses = []
                            for fc in msg.tool_call.function_calls:
                                args = dict(fc.args or {})
                                t0 = time.perf_counter()
                                result = await run_tool(fc.name, args, session_id)
                                ms = round((time.perf_counter() - t0) * 1000, 1)
                                if fc.name == "verify_pack":
                                    meter.scans += 1
                                    await send_json({"type": "verdict", "result": result})
                                await send_json({"type": "tool", "name": fc.name, "args": args,
                                                 "result": result, "ms": ms})
                                responses.append(types.FunctionResponse(id=fc.id, name=fc.name,
                                                                        response={"result": result}))
                            await session.send_tool_response(function_responses=responses)
                        if msg.usage_metadata:
                            u = msg.usage_metadata
                            meter.tokens["prompt"] = max(meter.tokens["prompt"], u.prompt_token_count or 0)
                            meter.tokens["response"] += u.response_token_count or 0
                        if msg.go_away:
                            await send_json({"type": "error", "message": "Session ending soon, please reconnect."})

            up = asyncio.create_task(upstream())
            down = asyncio.create_task(downstream())
            done, pending = await asyncio.wait({up, down}, timeout=MAX_SESSION_SECONDS,
                                               return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                    raise t.exception()
            if not done:
                await send_json({"type": "error", "message": f"Demo sessions are limited to {MAX_SESSION_SECONDS // 60} minutes."})
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # surface errors to the UI instead of silently dropping
        await send_json({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        store.add_event("error", f"Session error: {type(exc).__name__}: {exc}", {}, session_id, level="warn")
    finally:
        _active -= 1
        state["closed"] = True
        asyncio.get_running_loop().call_later(60, evidence.forget, session_id)
        store.upsert_session(session_id, status="ended", **meter.summary())
        store.add_event("session", f"Live session ended ({meter.summary()['scans']} scans, "
                                   f"est. ${meter.summary()['est_cost_usd']})", meter.summary(), session_id)
        try:
            await ws.close()
        except Exception:
            pass
