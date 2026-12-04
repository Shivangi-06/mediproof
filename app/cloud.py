"""Google Cloud sinks, each switched on by an env var and safe to leave off.

BQ_DATASET      -> every scan and case is streamed to BigQuery (tables `scans`, `cases`) for Looker Studio
PUBSUB_TOPIC    -> every new case (and every SUSPECT scan) is published as an alert message
"""
from __future__ import annotations

import json
import logging
import os
import threading

from .store import now_iso

log = logging.getLogger("mediproof.cloud")

BQ_DATASET = os.environ.get("BQ_DATASET", "")
PUBSUB_TOPIC = os.environ.get("PUBSUB_TOPIC", "")
PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "")

_bq = None
_pub = None
status = {"bigquery_rows": 0, "pubsub_messages": 0, "last_error": None}

SCAN_SCHEMA = [
    ("scan_id", "STRING"), ("at", "TIMESTAMP"), ("city", "STRING"), ("brand", "STRING"), ("gtin", "STRING"),
    ("lot", "STRING"), ("serial", "STRING"), ("expiry", "STRING"), ("verdict", "STRING"), ("category", "STRING"),
    ("reasons", "STRING"), ("source", "STRING"), ("read_confidence", "STRING"), ("total_ms", "FLOAT"),
    ("engine", "STRING"), ("second_read_agrees", "BOOLEAN"), ("has_photo", "BOOLEAN"), ("session_id", "STRING"),
]
CASE_SCHEMA = [
    ("case_id", "STRING"), ("created_at", "TIMESTAMP"), ("updated_at", "TIMESTAMP"), ("scan_id", "STRING"),
    ("status", "STRING"), ("brand", "STRING"), ("lot", "STRING"), ("serial", "STRING"), ("city", "STRING"),
    ("category", "STRING"), ("report_status", "STRING"), ("regulator", "STRING"), ("triage_minutes", "FLOAT"),
]


def _bg(fn, *a):
    threading.Thread(target=fn, args=a, daemon=True).start()


def _insert(table: str, row: dict):
    global _bq
    try:
        if _bq is None:
            from google.cloud import bigquery
            _bq = bigquery.Client(project=PROJECT or None)
        errors = _bq.insert_rows_json(f"{_bq.project}.{BQ_DATASET}.{table}", [row])
        if errors:
            raise RuntimeError(str(errors)[:300])
        status["bigquery_rows"] += 1
    except Exception as exc:
        status["last_error"] = f"bigquery: {exc}"[:300]
        log.warning("BigQuery insert failed: %s", exc)


def _publish(payload: dict, attrs: dict):
    global _pub
    try:
        if _pub is None:
            from google.cloud import pubsub_v1
            _pub = pubsub_v1.PublisherClient()
        topic = PUBSUB_TOPIC if PUBSUB_TOPIC.startswith("projects/") else _pub.topic_path(PROJECT, PUBSUB_TOPIC)
        _pub.publish(topic, json.dumps(payload, default=str).encode(), **attrs).result(timeout=10)
        status["pubsub_messages"] += 1
    except Exception as exc:
        status["last_error"] = f"pubsub: {exc}"[:300]
        log.warning("Pub/Sub publish failed: %s", exc)


def scan_row(s: dict) -> dict:
    sr = s.get("second_read") or {}
    seen = [v for v in (sr.get("agrees") or {}).values() if v is not None]
    return {"scan_id": s["scan_id"], "at": s["at"], "city": s.get("city"), "brand": s.get("brand"),
            "gtin": s.get("gtin"), "lot": s.get("lot"), "serial": s.get("serial"), "expiry": s.get("expiry"),
            "verdict": s.get("verdict"), "category": s.get("category"), "reasons": " | ".join(s.get("reasons") or []),
            "source": s.get("source"), "read_confidence": s.get("read_confidence"), "total_ms": s.get("total_ms"),
            "engine": s.get("engine"), "second_read_agrees": all(seen) if seen else None,
            "has_photo": any(e["kind"] == "photo" for e in s.get("evidence") or []), "session_id": s.get("session_id")}


def case_row(c: dict) -> dict:
    rr = c.get("regulator_report") or {}
    return {"case_id": c["case_id"], "created_at": c["created_at"], "updated_at": c.get("updated_at") or now_iso(),
            "scan_id": c.get("scan_id"), "status": c.get("status"), "brand": c.get("brand"), "lot": c.get("lot"),
            "serial": c.get("serial"), "city": c.get("city"), "category": c.get("category"),
            "report_status": rr.get("status"), "regulator": rr.get("regulator"),
            "triage_minutes": c.get("triage_minutes")}


def publish_scan(scan: dict | None):
    if not scan:
        return
    if BQ_DATASET:
        _bg(_insert, "scans", scan_row(scan))
    if PUBSUB_TOPIC and scan.get("verdict") == "SUSPECT":
        _bg(_publish, {"type": "suspect_scan", **scan_row(scan)}, {"type": "suspect_scan",
                                                                  "category": scan.get("category") or ""})


def publish_case(case: dict | None, event: str = "case_opened"):
    if not case:
        return
    if BQ_DATASET:
        _bg(_insert, "cases", case_row(case))
    if PUBSUB_TOPIC:
        _bg(_publish, {"type": event, **case_row(case)}, {"type": event})


def describe() -> dict:
    return {"bigquery": f"{PROJECT}.{BQ_DATASET}" if BQ_DATASET else None, "pubsub": PUBSUB_TOPIC or None,
            "evidence_bucket": os.environ.get("EVIDENCE_BUCKET") or None,
            "store": os.environ.get("STORE", "memory"),
            "vertex_search_engine": os.environ.get("VERTEX_SEARCH_ENGINE") or None,
            "gs1_live_api": bool(os.environ.get("GS1_VERIFY_URL") and os.environ.get("GS1_API_KEY")), **status}
