from app import gs1


def test_check_digit():
    assert gs1.gtin_check_digit_ok("08901234567012")
    assert not gs1.gtin_check_digit_ok("08901234567011")
    assert gs1.gtin_check_digit_ok("4006381333931")  # well-known EAN-13 example


def test_digital_link():
    d = gs1.parse("https://id.mediproof.example/01/08901234567012/10/OX2291/21/A7K9P2M4?17=270930")
    assert d.source_format == "digital_link"
    assert (d.gtin, d.lot, d.serial, d.expiry) == ("08901234567012", "OX2291", "A7K9P2M4", "2027-09-30")
    assert d.gtin_valid


def test_bracketed():
    d = gs1.parse("(01)08901234567012(17)270930(10)OX2291(21)5H7Q88K2")
    assert d.lot == "OX2291" and d.serial == "5H7Q88K2" and d.expiry == "2027-09-30"


def test_element_string_with_gs():
    raw = "]d2" + "0108901234567012" + "17270900" + "10OX2219" + gs1.GS + "21B3N8Q1R6"
    d = gs1.parse(raw)
    assert d.gtin == "08901234567012"
    assert d.lot == "OX2219"
    assert d.serial == "B3N8Q1R6"
    assert d.expiry == "2027-09-30"  # day 00 = last day of month


def test_not_gs1():
    d = gs1.parse("hello world")
    assert d.errors and d.gtin is None
