"""ADK agent team: verification ParallelAgent, extraction / case / investigator LlmAgents (with a fake model)."""
import asyncio
import json

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from app import agents, evidence
from app.store import store
from app.tools import create_case, verify_pack


class FakeLlm(BaseLlm):
    """Answers like Gemini would: JSON for schema agents, a tool call then text for the investigator."""
    model: str = "fake-gemini"

    async def generate_content_async(self, llm_request, stream=False):
        sys = str(llm_request.config.system_instruction or "")
        last = llm_request.contents[-1]
        if "extraction agent" in sys:
            text = json.dumps({"product_name": "Oncavia", "lot": "OX2291", "serial": "5H7Q88K2", "expiry": "09/2027",
                               "observations": ["hologram present"], "legibility": "high", "gtin": ""})
        elif "case agent" in sys:
            text = json.dumps({k: f"DRAFT - NOT SENT\nTo: {k}\nGemini draft" for k in agents.REGULATORS})
        elif any(p.function_response for p in last.parts or []):
            res = [p.function_response.response for p in last.parts if p.function_response][0]
            text = f"- {len(res['cases'])} open case(s)"
        else:
            yield LlmResponse(content=types.Content(role="model", parts=[
                types.Part(function_call=types.FunctionCall(name="list_cases", args={"status": "open"}))]))
            return
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


@pytest.fixture(autouse=True)
def fake_gemini(monkeypatch):
    store.reset()
    evidence.reset()
    monkeypatch.setattr(agents, "_model", FakeLlm())
    monkeypatch.setattr(agents, "gemini_ready", lambda: True)


def test_verification_runs_as_adk_parallel_agent():
    r = asyncio.run(verify_pack(gtin="08901234567012", lot="OX2291", serial="A7K9P2M4", city="Lucknow"))
    assert r["engine"].startswith("adk:verification_agent")
    assert [c["agent"] for c in r["checks"]] == ["gs1_registry_agent", "lot_agent", "serial_agent", "markers_agent"]


def test_after_scan_saves_evidence_and_second_read():
    async def go():
        evidence.remember_frame("S1", b"\xff\xd8fakejpeg")
        evidence.remember_audio("S1", b"\x00\x01" * 1600)
        r = await verify_pack(gtin="08901234567012", lot="OX2291", serial="5H7Q88K2", city="Lucknow", session_id="S1")
        await asyncio.sleep(0.3)
        return store.get_scan(r["scan_id"])
    scan = asyncio.run(go())
    kinds = sorted(e["kind"] for e in scan["evidence"])
    assert kinds == ["audio", "photo"]
    assert evidence.get(scan["scan_id"], "photo")[0] == b"\xff\xd8fakejpeg"
    assert evidence.get(scan["scan_id"], "audio")[0][:4] == b"RIFF"
    assert scan["second_read"]["agrees"] == {"lot": True, "serial": True}


def test_case_agent_drafts_three_regulators():
    async def go():
        r = await verify_pack(gtin="08901234567012", lot="OX2291", serial="5H7Q88K2", city="Lucknow")
        c = await create_case(r["scan_id"], True, "kept aside")
        first = store.get_case(c["case_id"])["regulator_report"]
        await asyncio.sleep(0.3)
        return first, store.get_case(c["case_id"])["regulator_report"]
    first, later = asyncio.run(go())
    assert first["drafted_by"] == "template" and set(first["drafts"]) == set(agents.REGULATORS)
    assert later["drafted_by"].startswith("case_agent")
    assert "Gemini draft" in later["drafts"]["WHO_GSMS"]


def test_investigator_agent_uses_tools():
    async def go():
        r = await verify_pack(gtin="08901234567012", lot="OX2291", serial="5H7Q88K2", city="Lucknow")
        await create_case(r["scan_id"], True)
        return await agents.investigate("how many open cases?")
    res = asyncio.run(go())
    assert res["answer"] == "- 1 open case(s)"
    assert "investigator_agent" in res["model"]


def test_template_fallback_when_gemini_off(monkeypatch):
    monkeypatch.setattr(agents, "gemini_ready", lambda: False)
    assert asyncio.run(agents.investigate("anything")) is None
    assert asyncio.run(agents.extract_label(b"x")) is None


def test_blank_photo_is_not_a_mismatch(monkeypatch):
    async def blank(_):
        return {"lot": "", "serial": "", "observations": [], "model": "fake"}
    monkeypatch.setattr(agents, "extract_label", blank)

    async def go():
        evidence.remember_frame("S2", b"\xff\xd8face")
        r = await verify_pack(gtin="08901234567012", lot="OX2291", serial="5H7Q88K2", city="Lucknow", session_id="S2")
        await asyncio.sleep(0.2)
        return store.get_scan(r["scan_id"])
    scan = asyncio.run(go())
    assert scan["second_read"]["agrees"] == {"lot": None, "serial": None}
    assert any("no lot or serial visible" in e["message"] for e in store.list_events())
    from app.cloud import scan_row
    assert scan_row(scan)["second_read_agrees"] is None
