from fastapi.testclient import TestClient

from app.main import app
from app.store import store

client = TestClient(app)


def setup_function():
    store.reset()


def test_pages_and_health():
    assert client.get("/api/health").json()["ok"]
    assert "MediProof" in client.get("/").text
    assert "Integrity Console" in client.get("/console").text


def test_verify_then_case_flow_via_rest():
    r = client.post("/api/verify", json={"product_name": "Oncavia", "lot": "OX2291", "serial": "5H7Q88K2",
                                         "city": "Aminabad, Lucknow"}).json()
    assert r["verdict"] == "SUSPECT"
    m = client.get("/api/metrics").json()
    assert m["scans"] == 1 and m["by_verdict"]["SUSPECT"] == 1


def test_parse_endpoint():
    d = client.post("/api/gs1/parse", json={"raw": "(01)08901234567012(10)OX2291(21)A7K9P2M4"}).json()
    assert d["gtin_valid"] is True
