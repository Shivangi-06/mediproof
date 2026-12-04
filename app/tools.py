"""MediProof tools: the actions the voice agent can take.

verify_pack          -> runs four checks in parallel against brand-owner records + GS1 registry
create_case          -> only after the reporter confirms the spoken read-back
cancel_case          -> undo window for a case opened by mistake
log_verified_sighting-> records a consistent pack
request_human_review -> exception path (unreadable code, noise, out-of-policy)
get_case_status      -> look up a case
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import date, datetime

from google.genai import types

from . import gs1
from .store import store, new_id, now_iso

UNDO_WINDOW_SECONDS = 15 * 60
HOME_MARKET = "IN"


def _norm(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


# --------------------------------------------------------------------------- checks
async def check_gtin(gtin: str) -> dict:
    t0 = time.perf_counter()
    if not gtin:
        return {"check": "gs1_registry", "status": "unknown", "reason": "No GTIN read from the pack", "ms": 0}
    ok_digit = gs1.gtin_check_digit_ok(gtin)
    if not ok_digit:
        return {"check": "gs1_registry", "status": "fail", "severity": "high",
                "reason": f"GTIN {gtin} has an invalid GS1 check digit", "ms": _ms(t0)}
    entry = store.gs1_cache.get(gtin)
    source = "cache"
    live_url = os.environ.get("GS1_VERIFY_URL")
    if entry is None and live_url:
        entry = await _gs1_live_lookup(live_url, gtin)
        source = "verified_by_gs1"
    if entry is None:
        return {"check": "gs1_registry", "status": "unknown",
                "reason": f"GTIN {gtin} is well-formed but not found in the registry cache", "ms": _ms(t0)}
    if not entry.get("valid"):
        return {"check": "gs1_registry", "status": "fail", "severity": "high",
                "reason": f"GTIN {gtin} is not licensed in the GS1 registry", "ms": _ms(t0)}
    return {"check": "gs1_registry", "status": "pass", "source": source,
            "reason": f"GTIN valid, licensed to {entry.get('company')}", "ms": _ms(t0)}


async def _gs1_live_lookup(url, gtin):
    """Adapter for a Verified by GS1 API account (via a GS1 member organisation).

    The exact endpoint and auth header are set per member organisation, so both are
    configurable. Returns None on any failure so the check falls back to 'unknown'.
    """
    try:
        import httpx
        headers = {}
        if os.environ.get("GS1_API_KEY"):
            headers[os.environ.get("GS1_API_KEY_HEADER", "APIKey")] = os.environ["GS1_API_KEY"]
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(url, params={"gtin": gtin}, headers=headers)
        if r.status_code != 200:
            return None
        body = r.json()
        item = body[0] if isinstance(body, list) and body else body
        company = (item.get("licenseeName") or item.get("companyName") or item.get("company") or "registered company")
        return {"valid": True, "company": company}
    except Exception:
        return None


async def check_lot(gtin: str, lot: str, printed_expiry: str | None, city: str) -> dict:
    t0 = time.perf_counter()
    rec = store.get_lot(lot)
    if not lot:
        return {"check": "lot_distribution", "status": "unknown", "reason": "No lot number read", "ms": 0}
    if rec is None:
        return {"check": "lot_distribution", "status": "fail", "severity": "high",
                "reason": f"Lot {lot} does not exist in the manufacturer's batch records", "ms": _ms(t0)}
    problems = []
    if gtin and rec["gtin"] != gtin:
        problems.append(f"lot {lot} belongs to a different product")
    if rec["market"] != HOME_MARKET:
        problems.append(f"lot {lot} was made for {rec['market_name']}, not for sale in India (diversion)")
    if printed_expiry and rec.get("expiry") and printed_expiry[:7] != rec["expiry"][:7]:
        problems.append(f"printed expiry {printed_expiry[:7]} does not match batch record {rec['expiry'][:7]}")
    if rec.get("expiry") and rec["expiry"] < date.today().isoformat():
        problems.append(f"lot {lot} expired on {rec['expiry']}")
    if problems:
        return {"check": "lot_distribution", "status": "fail", "severity": "high",
                "reason": "; ".join(problems), "ms": _ms(t0)}
    note = ""
    if city and rec.get("shipped_to") and not any(c.lower() in city.lower() for c in rec["shipped_to"]):
        note = f" (not on the usual route for {city}; noted, not flagged)"
    return {"check": "lot_distribution", "status": "pass",
            "reason": f"Lot {lot} is a domestic batch, expiry {rec['expiry']}{note}", "ms": _ms(t0)}


async def check_serial(gtin: str, serial: str, lot: str, city: str) -> dict:
    t0 = time.perf_counter()
    if not serial:
        return {"check": "serial_history", "status": "unknown", "reason": "No serial number read", "ms": 0}
    rec = store.get_serial(gtin, serial)
    if rec is None:
        return {"check": "serial_history", "status": "fail", "severity": "high",
                "reason": f"Serial {serial} was never issued for this product", "ms": _ms(t0)}
    if lot and rec["lot"] != lot.upper():
        return {"check": "serial_history", "status": "fail", "severity": "high",
                "reason": f"Serial {serial} belongs to lot {rec['lot']}, not {lot}", "ms": _ms(t0)}
    if rec["status"] == "dispensed":
        # where it was sold to a patient (the company/pharmacy record), not a later MediProof check
        sold = [x for x in rec["scans"] if x.get("by") != "MediProof field check"] or rec["scans"]
        last = sold[0] if sold else {}
        where = f" in {last.get('city')} on {last.get('at', '')[:10]}" if last else ""
        return {"check": "serial_history", "status": "fail", "severity": "high",
                "reason": f"Serial {serial} was already dispensed{where}: likely a copied code", "ms": _ms(t0)}
    other = [s for s in rec["scans"] if city and s["city"].lower() not in city.lower()]
    if other:
        last = other[-1]
        return {"check": "serial_history", "status": "fail", "severity": "high",
                "reason": f"Serial {serial} was already scanned in {last['city']} on {last['at'][:10]}: likely a copied code",
                "ms": _ms(t0)}
    return {"check": "serial_history", "status": "pass",
            "reason": f"Serial {serial} issued for lot {rec['lot']}, no conflicting scans", "ms": _ms(t0)}


async def check_markers(gtin: str, brand: str, lot: str, observations: str) -> dict:
    t0 = time.perf_counter()
    hits = []
    obs = (observations or "").lower()
    for m in store.markers_for(gtin):
        for sign in m["signs"]:
            words = [w for w in re.findall(r"[a-z]{4,}", sign.lower()) if w not in {"instead", "printed", "than"}]
            if words and sum(w in obs for w in words) >= max(2, len(words) // 2):
                hits.append(f"matches known fake variant {m['id']}: {sign}")
    alerts = store.alerts_for(brand, lot)
    for a in alerts:
        hits.append(f"lot {a['lot']} is on {a['source']} ({a['month']})")
    if hits:
        return {"check": "fake_markers_and_alerts", "status": "fail", "severity": "high",
                "reason": "; ".join(hits), "ms": _ms(t0)}
    return {"check": "fake_markers_and_alerts", "status": "pass",
            "reason": "No known fake-variant signs or regulator alerts", "ms": _ms(t0)}


_tasks: set = set()


def _background(coro):
    """Fire-and-forget agent work (evidence, second read, report drafts) so the voice reply is never delayed."""
    try:
        t = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        coro.close()
        return None
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return t


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000, 1)


# --------------------------------------------------------------------------- tool entry points
async def verify_pack(product_name: str = "", gtin: str = "", lot: str = "", serial: str = "",
                      expiry: str = "", raw_code: str = "", city: str = "", label_observations: str = "",
                      read_confidence: str = "high", source: str = "camera", session_id: str | None = None) -> dict:
    t0 = time.perf_counter()
    parsed = None
    if raw_code:
        parsed = gs1.parse(raw_code)
        gtin = gtin or parsed.gtin or ""
        lot = lot or parsed.lot or ""
        serial = serial or parsed.serial or ""
        expiry = expiry or parsed.expiry or ""
    gtin = _norm(gtin)
    if gtin and len(gtin) < 14 and gtin.isdigit():
        gtin = gtin.zfill(14)
    lot, serial = _norm(lot), _norm(serial)
    product = store.get_product(gtin) if gtin else None
    if product is None and product_name:
        g2, p2 = store.find_product_by_brand(product_name)
        if p2:
            gtin, product = g2, p2
    brand = (product or {}).get("brand", product_name)
    expiry_iso = _expiry_to_iso(expiry)

    scan_id = new_id("SC")
    base = {"scan_id": scan_id, "at": now_iso(), "city": city, "source": source, "brand": brand,
            "gtin": gtin, "lot": lot, "serial": serial, "expiry": expiry_iso, "read_confidence": read_confidence,
            "label_observations": label_observations, "session_id": session_id}

    missing = [n for n, v in (("product", gtin), ("lot", lot), ("serial", serial)) if not v]
    if missing or read_confidence == "low":
        why = f"could not read: {', '.join(missing)}" if missing else "low confidence reading (glare, blur or noise)"
        result = {**base, "verdict": "UNCERTAIN", "category": "uncertain", "reasons": [why], "checks": [],
                  "next_step": "Ask the reporter to tilt the pack away from the light and re-scan, or read the "
                               "lot and serial aloud digit by digit. After two failed tries call request_human_review.",
                  "total_ms": _ms(t0)}
        store.put_scan(result)
        store.add_event("exception", f"Unclear read for {brand or 'pack'}: {why}", {"scan_id": scan_id},
                        session_id, level="warn")
        from . import agents
        _background(agents.after_scan(scan_id, session_id))
        return result

    from . import agents  # ADK verification_agent: four check agents in a ParallelAgent
    checks, engine = await agents.run_checks({"gtin": gtin, "lot": lot, "serial": serial, "expiry_iso": expiry_iso,
                                              "city": city, "brand": brand, "observations": label_observations})
    fails = [c for c in checks if c["status"] == "fail"]
    unknown = [c for c in checks if c["status"] == "unknown"]
    if fails:
        verdict = "SUSPECT"
        next_step = ("Tell the reporter it is SUSPECTED (never 'confirmed fake'), give the top 2 reasons, ask them to "
                     "keep the pack aside, and ask permission to open a case. Only call create_case after they say yes.")
    elif unknown:
        verdict = "UNCERTAIN"
        next_step = "Explain what could not be verified and call request_human_review."
    else:
        verdict = "CONSISTENT"
        next_step = ("Say the pack matches the company's records (do NOT say it is guaranteed genuine) and call "
                     "log_verified_sighting.")
    category = {"CONSISTENT": "verified", "UNCERTAIN": "uncertain"}.get(verdict)
    if verdict == "SUSPECT":
        lot_div = any(c["check"] == "lot_distribution" and "diversion" in c["reason"] for c in fails)
        fake_signs = any(c["check"] in ("serial_history", "gs1_registry") or "fake variant" in c["reason"] for c in fails)
        category = "diversion" if lot_div and not fake_signs else "counterfeit"
    result = {**base, "verdict": verdict, "category": category,
              "reasons": [c["reason"] for c in (fails or unknown or checks)],
              "checks": checks, "next_step": next_step, "gs1_parsed": parsed.to_dict() if parsed else None,
              "engine": engine, "total_ms": _ms(t0)}
    store.put_scan(result)
    _background(agents.after_scan(scan_id, session_id))
    store.record_serial_scan(gtin, serial, city or "unknown", "MediProof field check")
    store.add_event("verify", f"{brand} lot {lot} serial {serial}: {verdict}",
                    {"scan_id": scan_id, "verdict": verdict, "ms": result["total_ms"]}, session_id,
                    level="alert" if verdict == "SUSPECT" else "info")
    return result


def _expiry_to_iso(expiry: str) -> str:
    if not expiry:
        return ""
    e = expiry.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e):
        return e
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{2,4})", e)  # 09/27 or 09/2027
    if m:
        mm, yy = int(m.group(1)), m.group(2)
        year = int(yy) + 2000 if len(yy) == 2 else int(yy)
        return f"{year:04d}-{mm:02d}-01"
    if re.fullmatch(r"\d{6}", e):
        return gs1._yymmdd_to_iso(e) or ""
    return ""


async def create_case(scan_id: str, reporter_confirmed: bool, notes: str = "", session_id: str | None = None) -> dict:
    scan = store.get_scan(scan_id)
    if scan is None:
        return {"ok": False, "error": f"scan {scan_id} not found"}
    if not reporter_confirmed:
        return {"ok": False, "error": "Read the key details back and get a spoken yes before opening a case."}
    from . import agents
    case_id = new_id("MP")
    case = {"case_id": case_id, "scan_id": scan_id, "status": "open", "created_at": now_iso(), "updated_at": now_iso(),
            "created_ts": time.time(), "brand": scan["brand"], "gtin": scan["gtin"], "lot": scan["lot"],
            "serial": scan["serial"], "city": scan["city"], "verdict": scan["verdict"],
            "category": scan.get("category"), "reasons": scan["reasons"], "notes": notes,
            "evidence": scan.get("evidence") or [], "session_id": session_id,
            "undo_until": time.time() + UNDO_WINDOW_SECONDS}
    drafts = agents.template_drafts(case, scan)
    case["regulator_report"] = {"status": "awaiting_approval", "regulator": "CDSCO", "draft": drafts["CDSCO"],
                                "drafts": drafts, "drafted_by": "template"}
    store.put_case(case)
    _background(agents.draft_case_reports(case_id))
    store.add_event("case", f"Case {case_id} opened for {scan['brand']} lot {scan['lot']} in {scan['city'] or 'unknown city'}",
                    {"case_id": case_id}, session_id, level="alert")
    store.add_event("approval", f"Regulator report for {case_id} is waiting for human approval",
                    {"case_id": case_id}, session_id, level="warn")
    return {"ok": True, "case_id": case_id, "status": "open",
            "regulator_report": "drafted, waiting for investigator approval",
            "say": f"Case {case_id} opened. Investigator has been alerted. You can say 'cancel' within 15 minutes."}


async def cancel_case(case_id: str, reason: str = "", session_id: str | None = None) -> dict:
    case = store.get_case(case_id)
    if case is None:
        return {"ok": False, "error": f"case {case_id} not found"}
    if case["regulator_report"]["status"] == "approved":
        return {"ok": False, "error": "Report already approved by an investigator; cannot undo from the field."}
    if time.time() > case.get("undo_until", 0):
        return {"ok": False, "error": "Undo window (15 min) has passed; ask the investigator to close it."}
    store.update_case(case_id, status="cancelled", cancel_reason=reason,
                      regulator_report={**case["regulator_report"], "status": "withdrawn"})
    from . import cloud
    cloud.publish_case(store.get_case(case_id), "case_cancelled")
    store.add_event("undo", f"Case {case_id} cancelled from the field: {reason or 'no reason given'}",
                    {"case_id": case_id}, session_id, level="warn")
    return {"ok": True, "case_id": case_id, "status": "cancelled"}


async def log_verified_sighting(scan_id: str, session_id: str | None = None) -> dict:
    scan = store.get_scan(scan_id)
    if scan is None:
        return {"ok": False, "error": f"scan {scan_id} not found"}
    store.add_event("sighting", f"Verified sighting logged: {scan['brand']} lot {scan['lot']} in {scan['city']}",
                    {"scan_id": scan_id}, session_id)
    return {"ok": True, "logged": True}


async def request_human_review(reason: str, scan_id: str = "", details: str = "", session_id: str | None = None) -> dict:
    review_id = new_id("HR")
    store.put_review({"review_id": review_id, "scan_id": scan_id, "reason": reason, "details": details,
                      "status": "queued", "created_at": now_iso(), "session_id": session_id})
    store.add_event("human_review", f"Sent to human review ({review_id}): {reason}", {"review_id": review_id},
                    session_id, level="warn")
    return {"ok": True, "review_id": review_id, "say": "A reviewer will call back; keep the pack aside meanwhile."}


async def get_case_status(case_id: str, session_id: str | None = None) -> dict:
    case = store.get_case(case_id)
    if case is None:
        return {"ok": False, "error": f"case {case_id} not found"}
    return {"ok": True, "case_id": case_id, "status": case["status"],
            "regulator_report": case["regulator_report"]["status"]}


TOOL_FUNCS = {
    "verify_pack": verify_pack,
    "create_case": create_case,
    "cancel_case": cancel_case,
    "log_verified_sighting": log_verified_sighting,
    "request_human_review": request_human_review,
    "get_case_status": get_case_status,
}


async def run_tool(name: str, args: dict, session_id: str | None) -> dict:
    fn = TOOL_FUNCS.get(name)
    if fn is None:
        return {"ok": False, "error": f"unknown tool {name}"}
    try:
        return await fn(**(args or {}), session_id=session_id)
    except TypeError as exc:
        return {"ok": False, "error": f"bad arguments for {name}: {exc}"}


# --------------------------------------------------------------------------- declarations for Gemini
S = types.Schema
T = types.Type


def _decl(name, description, props, required):
    return types.FunctionDeclaration(
        name=name, description=description, behavior=types.Behavior.BLOCKING,
        parameters=S(type=T.OBJECT, properties=props, required=required))


FUNCTION_DECLARATIONS = [
    _decl("verify_pack",
          "Check a medicine pack against the brand owner's batch, distribution and serial records, the GS1 "
          "registry, known fake variants and regulator alerts. Call this only after reading the details back to "
          "the reporter and getting confirmation.",
          {"product_name": S(type=T.STRING, description="Brand name as printed, e.g. Oncavia"),
           "gtin": S(type=T.STRING, description="GTIN / product code if visible (digits)"),
           "lot": S(type=T.STRING, description="Batch / lot number exactly as confirmed by the reporter"),
           "serial": S(type=T.STRING, description="Serial number (SN) exactly as confirmed"),
           "expiry": S(type=T.STRING, description="Expiry as printed, e.g. 09/27"),
           "raw_code": S(type=T.STRING, description="Raw QR / DataMatrix text if a code was scanned"),
           "city": S(type=T.STRING, description="Where the pack was found, e.g. Aminabad, Lucknow"),
           "label_observations": S(type=T.STRING, description="Anything odd you saw on the pack: print position, "
                                   "fonts, hologram, foil colour, stickers"),
           "read_confidence": S(type=T.STRING, enum=["high", "medium", "low"],
                                description="How sure you are about the lot and serial reading"),
           "source": S(type=T.STRING, enum=["qr", "camera", "spoken"])},
          ["lot", "serial", "read_confidence"]),
    _decl("create_case",
          "Open an investigation case for a SUSPECT scan. Only after the reporter has said yes.",
          {"scan_id": S(type=T.STRING), "reporter_confirmed": S(type=T.BOOLEAN),
           "notes": S(type=T.STRING, description="Short notes in English from the conversation")},
          ["scan_id", "reporter_confirmed"]),
    _decl("cancel_case", "Undo a case the reporter opened by mistake (within 15 minutes).",
          {"case_id": S(type=T.STRING), "reason": S(type=T.STRING)}, ["case_id"]),
    _decl("log_verified_sighting", "Log a pack whose checks were all consistent.",
          {"scan_id": S(type=T.STRING)}, ["scan_id"]),
    _decl("request_human_review",
          "Send to a human reviewer when the pack cannot be read after two tries, the audio is too noisy, the "
          "request is unusual or out of policy, or checks are inconclusive.",
          {"reason": S(type=T.STRING), "scan_id": S(type=T.STRING), "details": S(type=T.STRING)}, ["reason"]),
    _decl("get_case_status", "Look up the status of a case by its id.",
          {"case_id": S(type=T.STRING)}, ["case_id"]),
]
