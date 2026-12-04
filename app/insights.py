"""Console insights: hotspot map data and the 'Ask Gemini' investigator assistant."""
from __future__ import annotations

import json
import os

from google import genai
from google.genai import types

from .store import store

ASK_MODEL = os.environ.get("ASK_MODEL", "gemini-3.5-flash")
ASK_LOCATION = os.environ.get("ASK_LOCATION", "global")

CITY_COORDS = {
    "delhi": ("Delhi", 28.61, 77.21), "lucknow": ("Lucknow", 26.85, 80.95), "kanpur": ("Kanpur", 26.45, 80.33),
    "kolkata": ("Kolkata", 22.57, 88.36), "mumbai": ("Mumbai", 19.08, 72.88), "hyderabad": ("Hyderabad", 17.39, 78.49),
    "bengaluru": ("Bengaluru", 12.97, 77.59), "bangalore": ("Bengaluru", 12.97, 77.59),
    "chennai": ("Chennai", 13.08, 80.27), "ahmedabad": ("Ahmedabad", 23.02, 72.57), "pune": ("Pune", 18.52, 73.86),
    "jaipur": ("Jaipur", 26.91, 75.79), "patna": ("Patna", 25.59, 85.14), "indore": ("Indore", 22.72, 75.86),
}


def city_key(city: str):
    c = (city or "").lower()
    for k, v in CITY_COORDS.items():
        if k in c:
            return v
    return None


def hotspots():
    pts: dict[str, dict] = {}
    for s in store.list_scans():
        hit = city_key(s.get("city"))
        if not hit:
            continue
        name, lat, lon = hit
        p = pts.setdefault(name, {"city": name, "lat": lat, "lon": lon, "counterfeit": 0, "diversion": 0,
                                  "verified": 0, "uncertain": 0})
        p[s.get("category") or "uncertain"] = p.get(s.get("category") or "uncertain", 0) + 1
    return sorted(pts.values(), key=lambda p: -(p["counterfeit"] + p["diversion"]))


MARKET_COORDS = {
    "IN": ("India", 22.0, 79.0), "KE": ("Kenya (Nairobi)", -1.29, 36.82), "NG": ("Nigeria (Lagos)", 6.52, 3.38),
    "US": ("United States", 39.0, -98.0), "AE": ("UAE (Dubai)", 25.2, 55.27), "BD": ("Bangladesh", 23.8, 90.4),
    "NP": ("Nepal", 27.7, 85.3), "LK": ("Sri Lanka", 6.93, 79.85), "ZA": ("South Africa", -26.2, 28.05),
    "GB": ("United Kingdom", 51.5, -0.13), "BR": ("Brazil", -15.8, -47.9),
}


def global_view():
    """World view: where suspect packs were found, plus diversion flows (intended market -> where found)."""
    flows: dict[tuple, dict] = {}
    for s in store.list_scans():
        if s.get("category") != "diversion":
            continue
        lot = store.get_lot(s.get("lot")) or {}
        src = MARKET_COORDS.get(lot.get("market", ""))
        dst = city_key(s.get("city"))
        if not (src and dst):
            continue
        k = (src[0], dst[0])
        f = flows.setdefault(k, {"from": src[0], "from_lat": src[1], "from_lon": src[2], "to": dst[0],
                                 "to_lat": dst[1], "to_lon": dst[2], "count": 0, "lots": []})
        f["count"] += 1
        if s["lot"] not in f["lots"]:
            f["lots"].append(s["lot"])
    return {"points": hotspots(), "flows": list(flows.values())}


_client = None


def _client_for_ask():
    global _client
    if _client is None:
        if os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true"):
            _client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location=ASK_LOCATION)
        else:
            _client = genai.Client()
    return _client


def _snapshot():
    scans = [{k: s.get(k) for k in ("scan_id", "at", "city", "brand", "lot", "serial", "verdict", "category", "reasons")}
             for s in store.list_scans()[:80]]
    cases = [{k: c.get(k) for k in ("case_id", "created_at", "status", "brand", "lot", "serial", "city", "reasons")}
             | {"report_status": c["regulator_report"]["status"]} for c in store.list_cases()[:50]]
    reviews = [{k: r.get(k) for k in ("review_id", "status", "reason", "created_at")} for r in store.list_reviews()[:30]]
    return {"scans": scans, "cases": cases, "human_reviews": reviews, "hotspots": hotspots()}


def _fallback_answer(q: str, snap: dict) -> str:
    sus = [s for s in snap["scans"] if s["verdict"] == "SUSPECT"]
    q = q.lower()
    hits = [s for s in sus if any(w in (s.get("city") or "").lower() for w in q.split())] or sus
    if not hits:
        return "No suspect packs recorded yet."
    lines = [f"{s['brand']} lot {s['lot']} SN {s['serial']} in {s['city']}: {s['reasons'][0]}" for s in hits[:6]]
    return f"{len(hits)} suspect scan(s):\n" + "\n".join(lines)


def ask(question: str) -> dict:
    snap = _snapshot()
    prompt = (
        "You are the investigator assistant in MediProof's product-integrity console for a pharma brand owner. "
        "Answer the investigator's question using ONLY the JSON data below. Be brief: at most 5 short bullet lines, "
        "mention case IDs, lots, serials and cities where relevant. Call packs 'suspected', never 'confirmed fake'. "
        "If the data does not answer the question, say so.\n\n"
        f"DATA:\n{json.dumps(snap, ensure_ascii=False)}\n\nQUESTION: {question}"
    )
    try:
        resp = _client_for_ask().models.generate_content(
            model=ASK_MODEL, contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=600))
        text = (resp.text or "").strip()
        if text:
            store.add_event("ask", f"Investigator asked Gemini: {question[:80]}")
            return {"answer": text, "model": ASK_MODEL}
    except Exception as exc:  # keep the console useful even if the model call fails
        store.add_event("error", f"Ask Gemini failed ({type(exc).__name__}); showing rule-based answer", level="warn")
    return {"answer": _fallback_answer(question, snap), "model": "rule-based fallback"}
