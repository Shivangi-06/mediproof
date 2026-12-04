"""MediProof agent team, built with the Agent Development Kit (ADK).

  Live voice agent (app/live.py, Gemini Live)       talks to the rep, reads the pack, calls tools
    -> verification_agent  (ADK ParallelAgent)      four check agents run at the same time:
         gs1_registry_agent    GTIN check digit + GS1 registry
         lot_agent             lot exists, right product, right market, expiry matches
         serial_agent          serial issued, right lot, not dispensed, not seen in another city
         markers_agent         known fake variants + regulator alerts
    -> extraction_agent    (ADK LlmAgent, Gemini vision)  second, independent read of the saved camera frame
    -> case_agent          (ADK LlmAgent)           drafts CDSCO / US FDA MedWatch / WHO GSMS reports
  Console
    -> investigator_agent  (ADK LlmAgent + tools)   answers investigator questions; same agent is
                                                    deployable to Vertex AI Agent Engine (see agent_engine/)

Every Gemini-backed agent has a deterministic fallback so the field flow never breaks.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import AsyncGenerator

from google.genai import types
from pydantic import BaseModel, Field

from .store import store, now_iso

log = logging.getLogger("mediproof.agents")

USE_ADK = os.environ.get("USE_ADK", "1").lower() not in ("0", "false", "no")
AGENT_MODEL = os.environ.get("AGENT_MODEL", os.environ.get("ASK_MODEL", "gemini-3.5-flash"))
AGENT_LOCATION = os.environ.get("AGENT_LOCATION", os.environ.get("ASK_LOCATION", "global"))
USE_GEMINI_AGENTS = os.environ.get("USE_GEMINI_AGENTS", "1").lower() not in ("0", "false", "no")

try:  # ADK is a hard requirement in production, but tests and minimal installs still work without it
    from google.adk.agents import BaseAgent, LlmAgent, ParallelAgent
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.events import Event, EventActions
    from google.adk.models.google_llm import Gemini
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    ADK_OK = True
except Exception as _exc:  # pragma: no cover
    ADK_OK = False
    log.warning("ADK not available (%s); using plain asyncio", _exc)

APP = "mediproof"
_sessions = InMemorySessionService() if ADK_OK else None


def _gemini_client():
    from google import genai
    if os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true"):
        return genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location=AGENT_LOCATION)
    return genai.Client()


_model = None


def _llm():
    global _model
    if _model is None:
        _model = Gemini(model=AGENT_MODEL, client=_gemini_client())
    return _model


def gemini_ready() -> bool:
    if not (ADK_OK and USE_GEMINI_AGENTS):
        return False
    return bool(os.environ.get("GOOGLE_GENAI_USE_VERTEXAI") or os.environ.get("GEMINI_API_KEY")
                or os.environ.get("GOOGLE_API_KEY"))


async def _run(agent, text: str = "", parts: list | None = None, state: dict | None = None) -> tuple[dict, str]:
    """Run one ADK agent in a throwaway session. Returns (final session state, final text)."""
    runner = Runner(app_name=APP, agent=agent, session_service=_sessions)
    sess = await _sessions.create_session(app_name=APP, user_id="mediproof", state=state or {})
    msg = types.Content(role="user", parts=(parts or []) + [types.Part(text=text or "run")])
    final = ""
    try:
        async for ev in runner.run_async(user_id="mediproof", session_id=sess.id, new_message=msg):
            if ev.content and ev.content.parts and ev.is_final_response():
                final = "".join(p.text or "" for p in ev.content.parts if not getattr(p, "thought", False))
        done = await _sessions.get_session(app_name=APP, user_id="mediproof", session_id=sess.id)
        return dict(done.state), final
    finally:
        await _sessions.delete_session(app_name=APP, user_id="mediproof", session_id=sess.id)


# =========================================================================== verification (ParallelAgent)
CHECK_ORDER = ("gs1_registry", "lot", "serial", "markers")


def _check_call(name: str, inp: dict):
    from . import tools
    if name == "gs1_registry":
        return tools.check_gtin(inp["gtin"])
    if name == "lot":
        return tools.check_lot(inp["gtin"], inp["lot"], inp["expiry_iso"], inp["city"])
    if name == "serial":
        return tools.check_serial(inp["gtin"], inp["serial"], inp["lot"], inp["city"])
    return tools.check_markers(inp["gtin"], inp["brand"], inp["lot"], inp["observations"])


if ADK_OK:
    class CheckAgent(BaseAgent):
        """A deterministic ADK agent that runs one record check and writes its result to session state."""
        check_name: str

        async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
            res = await _check_call(self.check_name, ctx.session.state["input"])
            res = {**res, "agent": self.name}
            yield Event(author=self.name, invocation_id=ctx.invocation_id,
                        actions=EventActions(state_delta={f"check:{self.check_name}": res}))

    def build_verification_agent():
        return ParallelAgent(
            name="verification_agent",
            description="Runs the four record checks for one medicine pack at the same time.",
            sub_agents=[CheckAgent(name=f"{n}_agent", check_name=n,
                                   description=f"{n.replace('_', ' ')} check") for n in CHECK_ORDER])

    verification_agent = build_verification_agent()


async def run_checks(inp: dict) -> tuple[list[dict], str]:
    """Run the four checks. Returns (checks in fixed order, engine name)."""
    if ADK_OK and USE_ADK:
        try:
            state, _ = await _run(verification_agent, state={"input": inp})
            out = [state.get(f"check:{n}") for n in CHECK_ORDER]
            if all(out):
                return out, "adk:verification_agent(parallel)"
        except Exception as exc:
            log.warning("ADK verification failed, falling back to asyncio: %s", exc)
    out = await asyncio.gather(*[_check_call(n, inp) for n in CHECK_ORDER])
    return list(out), "asyncio"


# =========================================================================== extraction agent (vision)
class LabelRead(BaseModel):
    product_name: str = Field("", description="Brand name printed on the pack")
    gtin: str = Field("", description="GTIN / product code if printed as text, digits only")
    lot: str = Field("", description="Batch / lot number exactly as printed")
    serial: str = Field("", description="Serial number (SN) exactly as printed")
    expiry: str = Field("", description="Expiry as printed, e.g. 09/2027")
    observations: list[str] = Field(default_factory=list,
                                    description="Packaging details worth noting: print quality, fonts, hologram, "
                                                "spelling, colour, seal; short phrases")
    legibility: str = Field("medium", description="high, medium or low: how clearly the printed codes can be read")


EXTRACTION_INSTRUCTION = (
    "You are MediProof's label extraction agent. You get one photo of a medicine pack taken at a chemist counter, "
    "often with glare, blur or a busy background. Read only what is actually printed. Never guess a character you "
    "cannot see; leave the field empty instead. Copy codes exactly (keep letters vs digits as printed). "
    "Add short packaging observations a counterfeit investigator would care about.")


def build_extraction_agent():
    return LlmAgent(name="extraction_agent", model=_llm(), instruction=EXTRACTION_INSTRUCTION,
                    description="Reads batch, serial, expiry and packaging details from a pack photo.",
                    output_schema=LabelRead, output_key="label_read",
                    generate_content_config=types.GenerateContentConfig(temperature=0))


async def extract_label(jpeg: bytes) -> dict | None:
    if not (jpeg and gemini_ready()):
        return None
    t0 = time.perf_counter()
    state, _ = await _run(build_extraction_agent(), text="Read this pack.",
                          parts=[types.Part(inline_data=types.Blob(mime_type="image/jpeg", data=jpeg))])
    read = state.get("label_read")
    if isinstance(read, str):
        read = json.loads(read)
    if read:
        read["ms"] = round((time.perf_counter() - t0) * 1000)
        read["model"] = AGENT_MODEL
    return read


def _same(a: str, b: str) -> bool:
    import re
    n = lambda s: re.sub(r"[^A-Z0-9]", "", (s or "").upper())
    return bool(n(a)) and n(a) == n(b)


async def after_scan(scan_id: str, session_id: str | None):
    """Background work after a verdict: save evidence, then a second independent read by the extraction agent."""
    from . import cloud, evidence
    scan = store.get_scan(scan_id)
    if not scan:
        return
    try:
        frame = evidence.latest_frame(session_id)
        items = evidence.save_for_scan(scan_id, session_id)
        if items:
            store.update_scan(scan_id, evidence=items)
            store.add_event("evidence", f"Evidence saved for {scan_id}: " + ", ".join(i["kind"] for i in items),
                            {"scan_id": scan_id}, session_id)
        read = await extract_label(frame) if frame else None
        if read:
            # per field: True = photo agrees, False = photo shows something different, None = not readable in photo
            agree = {k: (_same(read.get(k, ""), scan.get(k, "")) if read.get(k) else None) for k in ("lot", "serial")}
            store.update_scan(scan_id, second_read={**read, "agrees": agree})
            seen = [v for v in agree.values() if v is not None]
            if not seen:
                store.add_event("extraction", f"Extraction agent: no lot or serial visible in the saved photo for "
                                f"{scan_id} (camera not on the label)", {"scan_id": scan_id}, session_id)
            elif all(seen):
                store.add_event("extraction", f"Extraction agent confirms lot {scan['lot']} and serial "
                                f"{scan['serial']} from the photo", {"scan_id": scan_id}, session_id)
            else:
                store.add_event("extraction", f"Extraction agent read lot {read.get('lot') or '?'} / serial "
                                f"{read.get('serial') or '?'} from the photo; this differs from the spoken "
                                f"read for {scan_id}. Flagged for review.", {"scan_id": scan_id}, session_id,
                                level="warn")
        cloud.publish_scan(store.get_scan(scan_id))
    except Exception as exc:
        log.warning("after_scan failed for %s: %s", scan_id, exc)
        store.add_event("error", f"Post-scan agent work failed for {scan_id} ({type(exc).__name__})", level="warn")


# =========================================================================== case agent (regulator drafts)
REGULATORS = {
    "CDSCO": "State Drugs Control Department / CDSCO zonal office (India) - spurious / not-of-standard-quality "
             "drug complaint",
    "US_FDA": "US FDA MedWatch (Form 3500) / Office of Criminal Investigations - suspect counterfeit product report",
    "WHO_GSMS": "WHO Global Surveillance and Monitoring System for substandard and falsified medical products "
                "(rapid alert form)",
}


class RegulatorDrafts(BaseModel):
    CDSCO: str = Field(description="Complaint to the Indian State Drugs Controller / CDSCO zonal office")
    US_FDA: str = Field(description="US FDA MedWatch suspect counterfeit report")
    WHO_GSMS: str = Field(description="WHO GSMS substandard and falsified product alert")


def template_drafts(case: dict, scan: dict) -> dict:
    reasons = "\n".join(f"  - {r}" for r in scan.get("reasons", []))
    common = (f"Product: {scan['brand']} (GTIN {scan['gtin']})\nBatch/lot: {scan['lot']}   Serial: {scan['serial']}   "
              f"Expiry: {scan.get('expiry') or '-'}\nWhere found: {scan.get('city') or '-'}   Date: {scan['at'][:10]}\n"
              f"MediProof case: {case['case_id']} (scan {scan['scan_id']})\n\nGrounds for suspicion:\n{reasons}\n\n"
              f"Field notes: {case.get('notes') or '-'}\nPhysical sample retained for laboratory testing. This is a "
              f"suspicion pending laboratory confirmation, not a finding.")
    return {
        "CDSCO": f"DRAFT - NOT SENT\nTo: {REGULATORS['CDSCO']}\nSubject: Suspected spurious drug ({case['case_id']})\n\n"
                 f"{common}\n\nRequested action: sampling under Section 23 of the Drugs and Cosmetics Act 1940 and "
                 f"alert to retail chemists in the area.",
        "US_FDA": f"DRAFT - NOT SENT\nTo: {REGULATORS['US_FDA']}\nSubject: Suspect counterfeit product report "
                  f"({case['case_id']})\n\n{common}\n\nRelevance: product/lot is also distributed in US-linked "
                  f"supply chains; please check DSCSA transaction data for this lot and serial.",
        "WHO_GSMS": f"DRAFT - NOT SENT\nTo: {REGULATORS['WHO_GSMS']}\nSubject: Suspected falsified medical product "
                    f"({case['case_id']})\n\n{common}\n\nCategory (WHO): suspected falsified. Country of discovery: "
                    f"India.",
    }


CASE_INSTRUCTION = (
    "You are MediProof's case agent. Using ONLY the case JSON given, write three short, formal regulator report "
    "drafts (CDSCO India, US FDA MedWatch, WHO GSMS). Each draft starts with 'DRAFT - NOT SENT', has To/Subject "
    "lines, product, GTIN, batch, serial, expiry, where and when found, the grounds for suspicion as bullets, and a "
    "clear note that this is a suspicion pending laboratory confirmation. Do not invent facts, people or numbers. "
    "Under 180 words each.")


def build_case_agent():
    return LlmAgent(name="case_agent", model=_llm(), instruction=CASE_INSTRUCTION,
                    description="Drafts regulator reports for a suspect-pack case.",
                    output_schema=RegulatorDrafts, output_key="drafts",
                    generate_content_config=types.GenerateContentConfig(temperature=0.2))


async def draft_case_reports(case_id: str):
    """Background: replace the template drafts with Gemini-written drafts (kept only if all three come back)."""
    from . import cloud
    case = store.get_case(case_id)
    if not case:
        return
    scan = store.get_scan(case["scan_id"]) or {}
    cloud.publish_case(case)
    if not gemini_ready():
        return
    try:
        facts = {k: scan.get(k) for k in ("brand", "gtin", "lot", "serial", "expiry", "city", "at", "reasons",
                                          "label_observations", "second_read")}
        facts.update(case_id=case_id, notes=case.get("notes"))
        state, _ = await _run(build_case_agent(), text=json.dumps(facts, ensure_ascii=False, default=str))
        drafts = state.get("drafts")
        if isinstance(drafts, str):
            drafts = json.loads(drafts)
        if drafts and all(drafts.get(k) for k in REGULATORS):
            case = store.get_case(case_id)
            rr = {**case["regulator_report"], "drafts": drafts, "drafted_by": f"case_agent ({AGENT_MODEL})",
                  "draft": drafts[case["regulator_report"].get("regulator", "CDSCO")]}
            store.update_case(case_id, regulator_report=rr)
            store.add_event("case_agent", f"Case agent drafted CDSCO, US FDA and WHO GSMS reports for {case_id}",
                            {"case_id": case_id})
    except Exception as exc:
        log.warning("case agent failed for %s: %s", case_id, exc)
        store.add_event("case_agent", f"Case agent unavailable for {case_id}; template drafts kept", level="warn")


# =========================================================================== investigator agent (console)
def list_cases(status: str = "") -> dict:
    """List MediProof cases. status can be open, escalated, sent_to_lab, cancelled or empty for all."""
    cs = [c for c in store.list_cases() if not status or c["status"] == status]
    return {"cases": [{k: c.get(k) for k in ("case_id", "status", "brand", "lot", "serial", "city", "created_at")}
                      | {"report": c["regulator_report"]["status"], "top_reason": (c.get("reasons") or [""])[0]}
                      for c in cs[:30]]}


def get_case(case_id: str) -> dict:
    """Full details of one case, including reasons, report status and the linked scan."""
    c = store.get_case(case_id.strip().upper())
    if not c:
        return {"error": f"case {case_id} not found"}
    scan = store.get_scan(c["scan_id"]) or {}
    return {**{k: v for k, v in c.items() if k not in ("regulator_report",)},
            "report_status": c["regulator_report"]["status"],
            "scan": {k: scan.get(k) for k in ("verdict", "category", "reasons", "second_read", "evidence")}}


def recent_scans(verdict: str = "", city: str = "") -> dict:
    """Recent pack checks. Filter by verdict (SUSPECT, CONSISTENT, UNCERTAIN) and/or a city name."""
    out = [s for s in store.list_scans() if (not verdict or s["verdict"] == verdict.upper())
           and (not city or city.lower() in (s.get("city") or "").lower())]
    return {"scans": [{k: s.get(k) for k in ("scan_id", "at", "city", "brand", "lot", "serial", "verdict",
                                             "category")} | {"reason": (s.get("reasons") or [""])[0]}
                      for s in out[:40]]}


def city_hotspots() -> dict:
    """Counts of counterfeit, diversion, verified and uncertain scans per city."""
    from .insights import hotspots
    return {"hotspots": hotspots()}


def search_intel(query: str) -> dict:
    """Search known fake variants, regulator alerts and brand knowledge for a product, lot or keyword."""
    from . import search
    return search.search(query)


INVESTIGATOR_INSTRUCTION = (
    "You are the investigator assistant in MediProof, a product-integrity console for a pharma brand owner. "
    "Use the tools to look up cases, scans, hotspots and intel before answering; never answer from memory. "
    "Be brief: at most 5 short bullet lines, with case IDs, lots, serials and cities. Call packs 'suspected', never "
    "'confirmed fake'. Separate diversion (genuine export lot sold in India) from counterfeit. If the data does not "
    "answer the question, say so.")

INVESTIGATOR_TOOLS = [list_cases, get_case, recent_scans, city_hotspots, search_intel]


def build_investigator_agent():
    return LlmAgent(name="investigator_agent", model=_llm(), instruction=INVESTIGATOR_INSTRUCTION,
                    description="Answers investigator questions about MediProof cases, scans and hotspots.",
                    tools=INVESTIGATOR_TOOLS,
                    generate_content_config=types.GenerateContentConfig(temperature=0.2))


async def investigate(question: str) -> dict | None:
    if not gemini_ready():
        return None
    try:
        _, text = await _run(build_investigator_agent(), text=question)
        if text.strip():
            return {"answer": text.strip(), "model": f"investigator_agent (ADK, {AGENT_MODEL})"}
    except Exception as exc:
        log.warning("investigator agent failed: %s", exc)
    return None


def describe() -> dict:
    """For /api/agents: what the agent team looks like and what is switched on."""
    return {
        "adk": ADK_OK, "adk_verification": ADK_OK and USE_ADK, "gemini_agents": gemini_ready(),
        "agent_model": AGENT_MODEL, "live_model": os.environ.get("LIVE_MODEL", "gemini-3.8-live"),
        "agents": [
            {"name": "live_voice_agent", "kind": "Gemini Live", "role": "Talks to the rep in Hinglish, reads the pack, "
             "calls tools"},
            {"name": "verification_agent", "kind": "ADK ParallelAgent",
             "role": "Runs " + ", ".join(f"{n}_agent" for n in CHECK_ORDER) + " at the same time"},
            {"name": "extraction_agent", "kind": "ADK LlmAgent (vision)", "role": "Second read of the saved pack photo"},
            {"name": "case_agent", "kind": "ADK LlmAgent", "role": "Drafts CDSCO / US FDA / WHO GSMS reports"},
            {"name": "investigator_agent", "kind": "ADK LlmAgent + 5 tools",
             "role": "Console Q&A; deployable to Agent Engine"},
        ],
    }
