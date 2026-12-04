from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, Body
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import gs1, insights
from .live import handle_session, MODEL
from .store import store, now_iso
from .tools import verify_pack

STATIC = Path(__file__).resolve().parent.parent / "static"
DEMO_CODE = os.environ.get("DEMO_CODE", "")

app = FastAPI(title="MediProof", version="0.1.0")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def no_cache(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith(("/api/", "/static/")) or request.url.path in ("/", "/console"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _check_code(code: str | None):
    if DEMO_CODE and code != DEMO_CODE:
        raise HTTPException(status_code=401, detail="Demo access code required")


@app.get("/")
def field_app():
    return FileResponse(STATIC / "index.html")


@app.get("/console")
def console():
    return FileResponse(STATIC / "console.html")


@app.get("/api/health")  # not /healthz: Cloud Run reserves paths ending in "z"
def health():
    return {"ok": True, "model": MODEL, "time": now_iso()}


@app.get("/api/config")
def config():
    return {"model": MODEL, "code_required": bool(DEMO_CODE),
            "cities": ["Aminabad, Lucknow", "Chandni Chowk, Delhi", "Bengaluru", "T. Nagar, Chennai",
                       "Dadar, Mumbai", "Kolkata"]}


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket, city: str = "Aminabad, Lucknow", code: str = ""):
    if DEMO_CODE and code != DEMO_CODE:
        await ws.accept()
        await ws.send_json({"type": "error", "message": "Wrong or missing demo access code."})
        await ws.close()
        return
    await handle_session(ws, city)


# ---------------------------------------------------------------- REST: field + console
@app.post("/api/verify")
async def api_verify(payload: dict = Body(...)):
    """Same check the voice agent runs, callable without voice (for tests and judges)."""
    allowed = {"product_name", "gtin", "lot", "serial", "expiry", "raw_code", "city", "label_observations",
               "read_confidence", "source"}
    args = {k: v for k, v in payload.items() if k in allowed}
    return await verify_pack(**args, session_id="REST")


@app.post("/api/gs1/parse")
def api_parse(payload: dict = Body(...)):
    return gs1.parse(payload.get("raw", "")).to_dict()


@app.post("/api/cases")
async def api_create_case(payload: dict = Body(...)):
    """Open a case from a scan (the voice agent uses the same function after a spoken yes)."""
    from .tools import create_case
    return await create_case(scan_id=payload.get("scan_id", ""), reporter_confirmed=bool(payload.get("confirmed")),
                             notes=payload.get("notes", ""), session_id="REST")


@app.get("/api/cases")
def api_cases():
    return store.list_cases()


@app.get("/api/scans")
def api_scans():
    return store.list_scans()[:50]


@app.get("/api/events")
def api_events(limit: int = 60):
    return store.list_events(limit)


@app.get("/api/reviews")
def api_reviews():
    return store.list_reviews()


@app.get("/api/sessions")
def api_sessions():
    return store.list_sessions()


@app.post("/api/cases/{case_id}/approve")
def approve(case_id: str, payload: dict = Body(default={})):
    case = store.get_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    if case["status"] == "cancelled":
        raise HTTPException(409, "case was cancelled from the field")
    rr = {**case["regulator_report"], "status": "approved", "approved_by": payload.get("by", "investigator"),
          "approved_at": now_iso()}
    store.update_case(case_id, regulator_report=rr, status="escalated")
    store.add_event("approval", f"Investigator approved regulator report for {case_id}", {"case_id": case_id})
    return store.get_case(case_id)


@app.post("/api/cases/{case_id}/reject")
def reject(case_id: str, payload: dict = Body(default={})):
    case = store.get_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    rr = {**case["regulator_report"], "status": "rejected", "note": payload.get("note", "")}
    store.update_case(case_id, regulator_report=rr, status="closed_no_action")
    store.add_event("approval", f"Investigator rejected report for {case_id}", {"case_id": case_id}, level="warn")
    return store.get_case(case_id)


@app.post("/api/cases/{case_id}/lab")
def send_to_lab(case_id: str):
    case = store.get_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    store.update_case(case_id, status="sent_to_lab", lab={"status": "sample requested", "at": now_iso()})
    store.add_event("lab", f"Sample for {case_id} sent to the lab for testing", {"case_id": case_id})
    return store.get_case(case_id)


@app.post("/api/ask")
def ask(payload: dict = Body(...)):
    q = (payload.get("question") or "").strip()
    if not q:
        raise HTTPException(400, "question is empty")
    return insights.ask(q[:500])


@app.get("/api/hotspots")
def api_hotspots():
    return insights.hotspots()


@app.post("/api/reviews/{review_id}/resolve")
def resolve_review(review_id: str, payload: dict = Body(default={})):
    r = store.update_review(review_id, status="resolved", resolution=payload.get("note", "resolved"))
    if not r:
        raise HTTPException(404, "review not found")
    store.add_event("human_review", f"Review {review_id} resolved", {"review_id": review_id})
    return r


@app.get("/api/metrics")
def metrics():
    scans = store.list_scans()
    cases = store.list_cases()
    sessions = store.list_sessions()
    by_verdict = {"CONSISTENT": 0, "SUSPECT": 0, "UNCERTAIN": 0}
    by_city: dict[str, dict] = {}
    verify_ms = []
    for s in scans:
        by_verdict[s["verdict"]] = by_verdict.get(s["verdict"], 0) + 1
        city = (s.get("city") or "unknown").split(",")[-1].strip() or "unknown"
        by_city.setdefault(city, {"SUSPECT": 0, "CONSISTENT": 0, "UNCERTAIN": 0})
        by_city[city][s["verdict"]] += 1
        if s.get("total_ms") is not None and s["verdict"] != "UNCERTAIN":
            verify_ms.append(s["total_ms"])
    lat = [x.get("avg_latency_ms") for x in sessions if x.get("avg_latency_ms")]
    cost = sum(x.get("est_cost_usd") or 0 for x in sessions)
    voice_scans = sum(x.get("scans") or 0 for x in sessions)
    automated = by_verdict["CONSISTENT"] + by_verdict["SUSPECT"]
    return {
        "scans": len(scans), "by_verdict": by_verdict, "by_city": by_city,
        "diversion": sum(1 for s in scans if s.get("category") == "diversion"),
        "counterfeit": sum(1 for s in scans if s.get("category") == "counterfeit"),
        "cases_open": sum(1 for c in cases if c["status"] == "open"),
        "awaiting_approval": sum(1 for c in cases if c["regulator_report"]["status"] == "awaiting_approval"),
        "reviews_queued": sum(1 for r in store.list_reviews() if r["status"] == "queued"),
        "avg_verify_ms": round(sum(verify_ms) / len(verify_ms), 1) if verify_ms else None,
        "avg_voice_latency_ms": round(sum(lat) / len(lat)) if lat else None,
        "automation_rate": round(automated / len(scans) * 100) if scans else None,
        "est_cost_usd_total": round(cost, 4),
        "est_cost_per_scan_usd": round(cost / voice_scans, 4) if voice_scans else None,
        "sessions": len(sessions),
    }


@app.post("/api/reset")
def reset(payload: dict = Body(default={})):
    _check_code(payload.get("code"))
    store.reset()
    return {"ok": True}
