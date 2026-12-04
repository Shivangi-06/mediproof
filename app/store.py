"""Data store.

Reference data (products, lots, serials, fake markers, regulator alerts) is loaded from
data/seed.json and plays the role of the brand owner's serialization / distribution records.

Operational data (scans, cases, review queue, action log) is kept in memory by default, or in
Firestore when STORE=firestore is set (needed if Cloud Run scales beyond one instance).
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
SEED_PATH = Path(__file__).resolve().parent.parent / "data" / "seed.json"


def now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


class MemoryStore:
    def __init__(self, seed_path: Path = SEED_PATH):
        self._lock = threading.Lock()
        self.reset(seed_path)

    def reset(self, seed_path: Path = SEED_PATH):
        with open(seed_path, encoding="utf-8") as f:
            seed = json.load(f)
        with self._lock:
            self.products = seed["products"]
            self.lots = seed["lots"]
            self.serials = seed["serials"]
            self.fake_markers = seed["fake_markers"]
            self.regulator_alerts = seed["regulator_alerts"]
            self.gs1_cache = {k: v for k, v in seed["gs1_registry_cache"].items() if not k.startswith("_")}
            self.scans: dict[str, dict] = {}
            self.cases: dict[str, dict] = {}
            self.reviews: dict[str, dict] = {}
            self.events: list[dict] = []
            self.sessions: dict[str, dict] = {}

    # ---- reference data -------------------------------------------------
    def get_product(self, gtin):
        return deepcopy(self.products.get(gtin))

    def find_product_by_brand(self, name: str):
        if not name:
            return None, None
        n = name.lower().replace(" ", "")
        for gtin, p in self.products.items():
            b = p["brand"].lower().replace(" ", "")
            if b in n or n in b:
                return gtin, deepcopy(p)
        return None, None

    def get_lot(self, lot):
        return deepcopy(self.lots.get((lot or "").upper()))

    def get_serial(self, gtin, serial):
        return deepcopy(self.serials.get(f"{gtin}|{(serial or '').upper()}"))

    def record_serial_scan(self, gtin, serial, city, by):
        key = f"{gtin}|{(serial or '').upper()}"
        with self._lock:
            if key in self.serials:
                self.serials[key]["scans"].append({"city": city, "at": now_iso(), "by": by})

    def markers_for(self, gtin):
        return [deepcopy(m) for m in self.fake_markers if m["gtin"] == gtin]

    def alerts_for(self, brand, lot):
        out = []
        for a in self.regulator_alerts:
            if a["brand"].lower() == (brand or "").lower() and a["lot"].upper() == (lot or "").upper():
                out.append(deepcopy(a))
        return out

    # ---- operational data ----------------------------------------------
    def add_event(self, kind, message, data=None, session_id=None, level="info"):
        ev = {"id": new_id("EV"), "at": now_iso(), "ts": time.time(), "kind": kind, "message": message,
              "level": level, "data": data or {}, "session_id": session_id}
        with self._lock:
            self.events.append(ev)
            self.events = self.events[-500:]
        return ev

    def list_events(self, limit=60):
        with self._lock:
            return list(reversed(self.events[-limit:]))

    def put_scan(self, scan):
        with self._lock:
            self.scans[scan["scan_id"]] = scan

    def get_scan(self, scan_id):
        return deepcopy(self.scans.get(scan_id))

    def update_scan(self, scan_id, **changes):
        with self._lock:
            if scan_id not in self.scans:
                return None
            self.scans[scan_id].update(changes)
            return deepcopy(self.scans[scan_id])

    def list_scans(self):
        with self._lock:
            return sorted(deepcopy(list(self.scans.values())), key=lambda s: s["at"], reverse=True)

    def put_case(self, case):
        with self._lock:
            self.cases[case["case_id"]] = case

    def get_case(self, case_id):
        return deepcopy(self.cases.get(case_id))

    def update_case(self, case_id, **changes):
        with self._lock:
            if case_id not in self.cases:
                return None
            self.cases[case_id].update(changes)
            self.cases[case_id]["updated_at"] = now_iso()
            return deepcopy(self.cases[case_id])

    def list_cases(self):
        with self._lock:
            return sorted(deepcopy(list(self.cases.values())), key=lambda c: c["created_at"], reverse=True)

    def put_review(self, review):
        with self._lock:
            self.reviews[review["review_id"]] = review

    def list_reviews(self):
        with self._lock:
            return sorted(deepcopy(list(self.reviews.values())), key=lambda r: r["created_at"], reverse=True)

    def update_review(self, review_id, **changes):
        with self._lock:
            if review_id in self.reviews:
                self.reviews[review_id].update(changes)
                return deepcopy(self.reviews[review_id])
        return None

    def upsert_session(self, session_id, **fields):
        with self._lock:
            s = self.sessions.setdefault(session_id, {"session_id": session_id, "started_at": now_iso()})
            s.update(fields)
            return deepcopy(s)

    def list_sessions(self):
        with self._lock:
            return deepcopy(list(self.sessions.values()))


class FirestoreStore(MemoryStore):
    """Same interface; operational collections are persisted to Firestore and reloaded on start-up,
    so cases survive restarts, redeploys and scale-to-zero."""

    COLLECTIONS = ("scans", "cases", "reviews", "events", "sessions")

    def __init__(self, seed_path: Path = SEED_PATH):
        from google.cloud import firestore  # imported lazily
        self.db = firestore.Client(database=os.environ.get("FIRESTORE_DB", "(default)"))
        self.prefix = os.environ.get("FIRESTORE_PREFIX", "mediproof_")
        from concurrent.futures import ThreadPoolExecutor
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="firestore")
        self._ready = False  # reset() during start-up must not wipe stored data
        super().__init__(seed_path)
        self._reload()
        self._ready = True

    def _col(self, name):
        return self.db.collection(self.prefix + name)

    def _save(self, coll, doc_id, data):
        # one background writer keeps writes in order and off the voice path
        self._writer.submit(self._write, coll, doc_id, deepcopy(data))

    def _write(self, coll, doc_id, data):
        try:
            self._col(coll).document(doc_id).set(data)
        except Exception as exc:  # keep the demo running if Firestore hiccups
            print(f"[firestore] write failed for {coll}/{doc_id}: {exc}")

    def _reload(self):
        try:
            for d in self._col("scans").stream():
                scan = d.to_dict()
                self.scans[scan["scan_id"]] = scan
                if scan.get("verdict") in ("SUSPECT", "CONSISTENT") and scan.get("serial"):
                    MemoryStore.record_serial_scan(self, scan["gtin"], scan["serial"], scan.get("city") or "unknown",
                                                   "MediProof field check")
            for d in self._col("cases").stream():
                c = d.to_dict()
                self.cases[c["case_id"]] = c
            for d in self._col("reviews").stream():
                r = d.to_dict()
                self.reviews[r["review_id"]] = r
            for d in self._col("sessions").stream():
                x = d.to_dict()
                self.sessions[x["session_id"]] = x
            evs = [d.to_dict() for d in self._col("events").order_by("ts").limit_to_last(500).get()]
            self.events = evs
            print(f"[firestore] reloaded {len(self.scans)} scans, {len(self.cases)} cases")
        except Exception as exc:
            print(f"[firestore] reload failed: {exc}")

    def reset(self, seed_path: Path = SEED_PATH):
        super().reset(seed_path)
        if not getattr(self, "_ready", False):
            return
        for name in self.COLLECTIONS:
            try:
                for d in self._col(name).list_documents(page_size=500):
                    d.delete()
            except Exception as exc:
                print(f"[firestore] reset failed for {name}: {exc}")

    def add_event(self, *a, **k):
        ev = super().add_event(*a, **k)
        self._save("events", ev["id"], ev)
        return ev

    def put_scan(self, scan):
        super().put_scan(scan)
        self._save("scans", scan["scan_id"], scan)

    def update_scan(self, scan_id, **changes):
        s = super().update_scan(scan_id, **changes)
        if s:
            self._save("scans", scan_id, s)
        return s

    def put_case(self, case):
        super().put_case(case)
        self._save("cases", case["case_id"], case)

    def update_case(self, case_id, **changes):
        c = super().update_case(case_id, **changes)
        if c:
            self._save("cases", case_id, c)
        return c

    def put_review(self, review):
        super().put_review(review)
        self._save("reviews", review["review_id"], review)

    def update_review(self, review_id, **changes):
        r = super().update_review(review_id, **changes)
        if r:
            self._save("reviews", review_id, r)
        return r

    def upsert_session(self, session_id, **fields):
        s = super().upsert_session(session_id, **fields)
        self._save("sessions", session_id, s)
        return s


def make_store():
    if os.environ.get("STORE", "memory").lower() == "firestore":
        try:
            return FirestoreStore()
        except Exception as exc:
            print(f"[firestore] unavailable ({exc}); using memory store")
    return MemoryStore()


store = make_store()
