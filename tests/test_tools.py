import asyncio

import pytest

from app.store import store
from app import tools


@pytest.fixture(autouse=True)
def fresh():
    store.reset()
    yield


def run(coro):
    return asyncio.run(coro)


def test_genuine_pack_is_consistent():
    r = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="A7K9P2M4", expiry="09/27",
                              city="Aminabad, Lucknow"))
    assert r["verdict"] == "CONSISTENT", r["reasons"]


def test_copied_serial_is_suspect():
    r = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="5H7Q88K2", city="Aminabad, Lucknow"))
    assert r["verdict"] == "SUSPECT"
    assert any("Chennai" in x for x in r["reasons"])


def test_export_lot_is_diversion():
    r = run(tools.verify_pack(product_name="Oncavia", lot="OX2219", serial="B3N8Q1R6", city="Aminabad, Lucknow"))
    assert r["verdict"] == "SUSPECT"
    assert any("Kenya" in x for x in r["reasons"])


def test_same_serial_scanned_in_two_cities_becomes_suspect():
    a = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="A7K9P2M4", city="Aminabad, Lucknow"))
    assert a["verdict"] == "CONSISTENT"
    b = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="A7K9P2M4", city="T. Nagar, Chennai"))
    assert b["verdict"] == "SUSPECT"


def test_low_confidence_is_uncertain_exception():
    r = run(tools.verify_pack(product_name="Oncavia", lot="OX22", serial="", read_confidence="low"))
    assert r["verdict"] == "UNCERTAIN"


def test_bad_check_digit_from_raw_code():
    r = run(tools.verify_pack(raw_code="(01)08901234567011(17)270930(10)OX2291(21)A7K9P2M4", city="Lucknow"))
    assert r["verdict"] == "SUSPECT"
    assert any("check digit" in x for x in r["reasons"])


def test_fake_marker_observation():
    r = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="B3N8Q1R6", city="Lucknow",
                              label_observations="hologram strip is missing and the brand font looks thinner"))
    assert r["verdict"] == "SUSPECT"
    assert any("FV-14" in x for x in r["reasons"])


def test_case_needs_confirmation_and_can_be_undone():
    r = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="5H7Q88K2", city="Lucknow"))
    no = run(tools.create_case(scan_id=r["scan_id"], reporter_confirmed=False))
    assert not no["ok"]
    yes = run(tools.create_case(scan_id=r["scan_id"], reporter_confirmed=True, notes="packing looked different"))
    assert yes["ok"]
    case = store.get_case(yes["case_id"])
    assert case["regulator_report"]["status"] == "awaiting_approval"
    undo = run(tools.cancel_case(case_id=yes["case_id"], reason="galti se"))
    assert undo["ok"] and store.get_case(yes["case_id"])["status"] == "cancelled"


def test_human_review_and_unknown_tool():
    r = run(tools.request_human_review(reason="too noisy"))
    assert r["ok"] and store.list_reviews()
    bad = run(tools.run_tool("nope", {}, None))
    assert not bad["ok"]


def test_declarations_build():
    names = [d.name for d in tools.FUNCTION_DECLARATIONS]
    assert set(names) == set(tools.TOOL_FUNCS)


def test_categories():
    exp = run(tools.verify_pack(product_name="Oncavia", lot="OX2219", serial="B3N8Q1R6", city="Delhi"))
    assert exp["category"] == "diversion"
    clone = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="5H7Q88K2", city="Delhi"))
    assert clone["category"] == "counterfeit"
    ok = run(tools.verify_pack(product_name="Oncavia", lot="OX2291", serial="A7K9P2M4", city="Delhi"))
    assert ok["category"] == "verified"


def test_dispensed_location_stays_the_original_sale():
    import asyncio
    from app.store import store
    from app.tools import verify_pack
    store.reset()
    for _ in range(2):
        r = asyncio.run(verify_pack(gtin="08901234567012", lot="OX2291", serial="5H7Q88K2", city="Aminabad, Lucknow"))
    assert any("dispensed in Chennai" in x for x in r["reasons"])
