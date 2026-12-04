"""Intel search: known fake variants, regulator alerts and product knowledge.

With VERTEX_SEARCH_ENGINE set (created by scripts/setup_search.py) queries go to Vertex AI Search.
Without it, the same documents are searched with a simple keyword match, so the agent always has an answer.
"""
from __future__ import annotations

import logging
import os
import re

from .store import store

log = logging.getLogger("mediproof.search")

ENGINE = os.environ.get("VERTEX_SEARCH_ENGINE", "")
LOCATION = os.environ.get("VERTEX_SEARCH_LOCATION", "global")
_client = None


def intel_documents() -> list[dict]:
    """The documents indexed in Vertex AI Search (also used by the keyword fallback)."""
    docs = []
    for gtin, p in store.products.items():
        docs.append({"id": f"product-{gtin}", "title": f"{p['brand']} product profile",
                     "kind": "product", "gtin": gtin, "brand": p["brand"],
                     "text": f"{p['brand']} ({p.get('generic', '')}), GTIN {gtin}, made by {p.get('manufacturer', '')}, "
                             f"pack {p.get('pack', '')}. High value: {p.get('high_value', False)}."})
    for m in store.fake_markers:
        brand = (store.products.get(m["gtin"]) or {}).get("brand", "")
        docs.append({"id": f"fake-{m['id']}", "title": f"Known fake variant {m['id']} of {brand}",
                     "kind": "fake_variant", "gtin": m["gtin"], "brand": brand,
                     "text": f"Fake variant {m['id']} of {brand}, first seen {m.get('first_seen', '')}. Signs: "
                             + "; ".join(m["signs"]) + "."})
    for i, a in enumerate(store.regulator_alerts):
        docs.append({"id": f"alert-{i}", "title": f"Regulator alert: {a['brand']} lot {a['lot']}",
                     "kind": "regulator_alert", "brand": a["brand"], "lot": a["lot"],
                     "text": f"{a['source']} ({a.get('month', '')}): {a['brand']} batch {a['lot']}. {a.get('note', '')}"})
    for lot, l in store.lots.items():
        if l.get("market") and l["market"] != "IN":
            brand = (store.products.get(l.get("gtin")) or {}).get("brand", "")
            docs.append({"id": f"lot-{lot}", "title": f"{brand} lot {lot} is export-only",
                         "kind": "distribution", "brand": brand, "lot": lot,
                         "text": f"Lot {lot} of {brand} was released only for market {l['market']}. Finding it at an "
                                 f"Indian chemist means diversion (grey market), not necessarily a fake."})
    return docs


def _keyword(query: str) -> list[dict]:
    words = [w for w in re.findall(r"[a-z0-9\-]+", query.lower()) if len(w) > 1]
    scored = []
    for d in intel_documents():
        hay = (d["title"] + " " + d["text"]).lower()
        score = sum(hay.count(w) for w in words)
        if score:
            scored.append((score, d))
    scored.sort(key=lambda x: -x[0])
    return [{"title": d["title"], "text": d["text"], "kind": d["kind"]} for _, d in scored[:5]]


def _vertex(query: str) -> list[dict]:
    global _client
    from google.cloud import discoveryengine_v1 as de
    if _client is None:
        opts = None
        if LOCATION != "global":
            from google.api_core.client_options import ClientOptions
            opts = ClientOptions(api_endpoint=f"{LOCATION}-discoveryengine.googleapis.com")
        _client = de.SearchServiceClient(client_options=opts)
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    serving = (f"projects/{project}/locations/{LOCATION}/collections/default_collection/engines/{ENGINE}"
               f"/servingConfigs/default_search")
    resp = _client.search(de.SearchRequest(serving_config=serving, query=query, page_size=5))
    out = []
    for r in resp.results:
        sd = dict(r.document.struct_data or {})
        out.append({"title": sd.get("title", r.document.id), "text": sd.get("text", ""), "kind": sd.get("kind", "")})
    return out


def search(query: str) -> dict:
    if ENGINE:
        try:
            hits = _vertex(query)
            return {"engine": "vertex_ai_search", "results": hits}
        except Exception as exc:
            log.warning("Vertex AI Search failed, using keyword search: %s", exc)
    return {"engine": "keyword", "results": _keyword(query)}
