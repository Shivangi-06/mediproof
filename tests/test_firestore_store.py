"""FirestoreStore against an in-memory fake: writes persist, a restart reloads them, start-up never wipes data."""
import time
import types as pytypes

import app.store as st


class _Doc:
    def __init__(self, coll, doc_id):
        self.coll, self.id = coll, doc_id

    def set(self, data):
        self.coll.data[self.id] = data

    def to_dict(self):
        return self.coll.data[self.id]

    def delete(self):
        self.coll.data.pop(self.id, None)


class _Coll:
    def __init__(self):
        self.data = {}

    def document(self, doc_id):
        return _Doc(self, doc_id)

    def stream(self):
        return [_Doc(self, k) for k in list(self.data)]

    def list_documents(self, page_size=500):
        return self.stream()

    def order_by(self, _):
        return self

    def limit_to_last(self, _):
        return self

    def get(self):
        return sorted(self.stream(), key=lambda d: d.to_dict().get("ts", 0))


class _DB:
    def __init__(self):
        self.colls = {}

    def collection(self, name):
        return self.colls.setdefault(name, _Coll())


def test_firestore_persist_and_reload(monkeypatch):
    db = _DB()
    import google.cloud.firestore as fs
    monkeypatch.setattr(fs, "Client", lambda **k: db)
    s1 = st.FirestoreStore()
    s1.put_scan({"scan_id": "SC-1", "at": "2026-12-04T10:00:00+05:30", "gtin": "08901234567012",
                 "serial": "5H7Q88K2", "city": "Lucknow", "verdict": "SUSPECT"})
    s1.put_case({"case_id": "MP-1", "created_at": "2026-12-04T10:00:00+05:30", "status": "open",
                 "regulator_report": {"status": "awaiting_approval"}})
    s1.update_case("MP-1", status="escalated")
    s1.add_event("case", "opened")
    s1._writer.shutdown(wait=True)

    s2 = st.FirestoreStore()  # simulated restart / redeploy
    assert s2.get_scan("SC-1")["verdict"] == "SUSPECT"
    assert s2.get_case("MP-1")["status"] == "escalated"
    assert s2.list_events()[0]["message"] == "opened"
    s2.reset()  # explicit demo reset does clear it
    s2._writer.shutdown(wait=True)
    assert not db.collection("mediproof_cases").data
