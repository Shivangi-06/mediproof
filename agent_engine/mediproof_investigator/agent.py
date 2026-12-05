"""MediProof investigator agent for Vertex AI Agent Engine (and the Gemini Enterprise app).

Same instruction and tools as the console's investigator agent (app/agents.py), but the tools read the
live MediProof service over HTTPS, so the agent can run anywhere: Agent Engine, `adk web`, or Gemini Enterprise.

Deploy:   adk deploy agent_engine --project=$PROJECT --region=us-central1 \
              --display_name="MediProof Investigator" agent_engine/mediproof_investigator
Try it:   adk web agent_engine
"""
import os

import httpx
from google.adk.agents import LlmAgent
from google.adk.models.google_llm import Gemini

API = os.environ.get("MEDIPROOF_API_URL", "http://localhost:8080").rstrip("/")


def _get(path: str, **params):
    r = httpx.get(f"{API}{path}", params=params, timeout=20)
    r.raise_for_status()
    return r.json()


def list_cases(status: str = "") -> dict:
    """List MediProof cases. status can be open, escalated, sent_to_lab, cancelled or empty for all."""
    cases = [c for c in _get("/api/cases") if not status or c["status"] == status]
    return {"cases": [{k: c.get(k) for k in ("case_id", "status", "brand", "lot", "serial", "city", "created_at",
                                             "category")} | {"report": c["regulator_report"]["status"],
                                                             "top_reason": (c.get("reasons") or [""])[0]}
                      for c in cases[:30]]}


def get_case(case_id: str) -> dict:
    """Full details of one case, including reasons and regulator report status."""
    for c in _get("/api/cases"):
        if c["case_id"] == case_id.strip().upper():
            rr = c.pop("regulator_report", {})
            return {**c, "report_status": rr.get("status"), "regulator": rr.get("regulator")}
    return {"error": f"case {case_id} not found"}


def recent_scans(verdict: str = "", city: str = "") -> dict:
    """Recent pack checks. Filter by verdict (SUSPECT, CONSISTENT, UNCERTAIN) and/or a city name."""
    out = [s for s in _get("/api/scans") if (not verdict or s["verdict"] == verdict.upper())
           and (not city or city.lower() in (s.get("city") or "").lower())]
    return {"scans": [{k: s.get(k) for k in ("scan_id", "at", "city", "brand", "lot", "serial", "verdict",
                                             "category")} | {"reason": (s.get("reasons") or [""])[0]}
                      for s in out[:40]]}


def city_hotspots() -> dict:
    """Counts of counterfeit, diversion, verified and uncertain scans per city."""
    return {"hotspots": _get("/api/hotspots")}


def search_intel(query: str) -> dict:
    """Search known fake variants, regulator alerts and brand knowledge for a product, lot or keyword."""
    return _get("/api/intel/search", q=query)


def _post(path: str, body: dict | None = None):
    r = httpx.post(f"{API}{path}", json=body or {}, timeout=20)
    if r.status_code >= 400:
        return {"error": r.json().get("detail", r.text)}
    return r.json()


def approve_report(case_id: str, regulator: str = "CDSCO") -> dict:
    """Approve and file the drafted regulator report for a case. regulator is CDSCO, US_FDA or WHO_GSMS.
    Only call this after the investigator has explicitly said to approve this case in this conversation."""
    c = _post(f"/api/cases/{case_id.strip().upper()}/approve",
              {"regulator": regulator, "by": "investigator via Gemini Enterprise"})
    if "error" in c:
        return c
    return {"case_id": c["case_id"], "status": c["status"], "report": c["regulator_report"]["status"],
            "regulator": c["regulator_report"]["regulator"], "triage_minutes": c.get("triage_minutes")}


def send_to_lab(case_id: str) -> dict:
    """Request laboratory testing of the physical sample for a case. Only after the investigator asks for it."""
    c = _post(f"/api/cases/{case_id.strip().upper()}/lab")
    if "error" in c:
        return c
    return {"case_id": c["case_id"], "status": c["status"], "lab": c.get("lab")}


def read_draft(case_id: str, regulator: str = "CDSCO") -> dict:
    """Show the drafted report text for a case for one regulator (CDSCO, US_FDA or WHO_GSMS) before approving."""
    for c in _get("/api/cases"):
        if c["case_id"] == case_id.strip().upper():
            rr = c["regulator_report"]
            return {"case_id": c["case_id"], "regulator": regulator, "status": rr["status"],
                    "draft": (rr.get("drafts") or {}).get(regulator, rr.get("draft"))}
    return {"error": f"case {case_id} not found"}


def kpis() -> dict:
    """Headline numbers: checks, suspected counterfeits, diversion alerts, triage time, cost per scan."""
    return _get("/api/metrics")


root_agent = LlmAgent(
    name="mediproof_investigator",
    model=Gemini(model=os.environ.get("AGENT_MODEL", "gemini-3.5-flash"),
                 client_kwargs={"location": os.environ.get("AGENT_LOCATION", "global")}),
    description="MediProof investigator: answers questions about suspected counterfeit and diversion cases found at chemist counters, shows regulator report drafts, and files approved reports or lab requests.",
    instruction=(
        "You are the investigator assistant in MediProof, a product-integrity console for a pharma brand owner. "
        "Use the tools to look up cases, scans, hotspots, KPIs and intel before answering; never answer from memory. "
        "Be brief: at most 5 short bullet lines, with case IDs, lots, serials and cities. Call packs 'suspected', "
        "never 'confirmed fake'. Separate diversion (genuine export lot sold in India) from counterfeit. If the data "
        "does not answer the question, say so. You can also act on cases: show a draft with read_draft, file a report with "
        "approve_report, or request lab testing with send_to_lab, but only after the investigator clearly asks for that "
        "action on a named case; confirm the case ID and regulator back to them first. Never approve on your own."),
    tools=[list_cases, get_case, recent_scans, city_hotspots, search_intel, kpis, read_draft, approve_report,
           send_to_lab],
)
