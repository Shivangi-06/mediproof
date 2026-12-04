"""GS1 parsing for medicine packs.

Supports the three formats found on Indian pharma packs:
  * GS1 Digital Link URI   https://id.example.com/01/08901234567893/10/OX2291/21/5H7Q88K2?17=270930
  * Bracketed element string (01)08901234567893(17)270930(10)OX2291(21)5H7Q88K2
  * Raw GS1 DataMatrix string with FNC1 / GS (\\x1d) separators: ]d2 0108901234567893 17270930 10OX2291<GS>215H7Q88K2

Only the Application Identifiers MediProof needs are interpreted:
  01 GTIN, 10 batch/lot, 11 production date, 17 expiry date, 21 serial number.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Optional
from urllib.parse import urlparse, parse_qs, unquote

GS = "\x1d"

# AI -> (fixed length or None for variable, max length)
AI_SPEC = {
    "00": (18, 18),
    "01": (14, 14),
    "02": (14, 14),
    "10": (None, 20),
    "11": (6, 6),
    "13": (6, 6),
    "15": (6, 6),
    "17": (6, 6),
    "21": (None, 20),
    "240": (None, 30),
    "713": (None, 20),  # NHRN (national healthcare reimbursement number)
}
AI_NAMES = {"01": "gtin", "10": "lot", "11": "mfg_date", "17": "expiry", "21": "serial"}


@dataclass
class GS1Data:
    gtin: Optional[str] = None
    lot: Optional[str] = None
    serial: Optional[str] = None
    expiry: Optional[str] = None      # ISO yyyy-mm-dd
    mfg_date: Optional[str] = None    # ISO yyyy-mm-dd
    gtin_valid: Optional[bool] = None
    source_format: str = "unknown"
    raw: str = ""
    errors: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def gtin_check_digit_ok(gtin: str) -> bool:
    """Standard GS1 mod-10 check digit for GTIN-8/12/13/14."""
    if not gtin or not gtin.isdigit() or len(gtin) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in gtin]
    body, check = digits[:-1], digits[-1]
    total = 0
    for i, d in enumerate(reversed(body)):
        total += d * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10 == check


def compute_check_digit(body: str) -> str:
    total = 0
    for i, d in enumerate(reversed([int(c) for c in body])):
        total += d * (3 if i % 2 == 0 else 1)
    return str((10 - total % 10) % 10)


def _yymmdd_to_iso(v: str) -> Optional[str]:
    if not v or len(v) != 6 or not v.isdigit():
        return None
    yy, mm, dd = int(v[:2]), int(v[2:4]), int(v[4:])
    year = 2000 + yy if yy < 50 else 1900 + yy
    if dd == 0:  # GS1: day 00 means last day of month
        import calendar
        dd = calendar.monthrange(year, mm)[1]
    try:
        return date(year, mm, dd).isoformat()
    except ValueError:
        return None


def _apply(result: GS1Data, ai: str, value: str):
    name = AI_NAMES.get(ai)
    if not name:
        return
    if name in ("expiry", "mfg_date"):
        iso = _yymmdd_to_iso(value)
        if iso is None:
            result.errors.append(f"bad date in AI {ai}: {value}")
        setattr(result, name, iso)
    elif name == "gtin":
        result.gtin = value.zfill(14)
    else:
        setattr(result, name, value)


def _parse_bracketed(s: str, result: GS1Data):
    for ai, value in re.findall(r"\((\d{2,4})\)([^()]+)", s):
        _apply(result, ai, value.strip())


def _parse_element_string(s: str, result: GS1Data):
    s = s.strip()
    for prefix in ("]d2", "]Q3", "]C1", "]e0"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    i = 0
    while i < len(s):
        if s[i] == GS:
            i += 1
            continue
        ai = None
        for length in (2, 3, 4):
            cand = s[i:i + length]
            if cand in AI_SPEC:
                ai = cand
                break
        if ai is None:
            result.errors.append(f"unknown AI at position {i}: {s[i:i+4]!r}")
            return
        i += len(ai)
        fixed, maxlen = AI_SPEC[ai]
        if fixed:
            value = s[i:i + fixed]
            i += fixed
        else:
            end = s.find(GS, i)
            end = len(s) if end == -1 else end
            value = s[i:min(end, i + maxlen)]
            i = end
        _apply(result, ai, value)


def _parse_digital_link(s: str, result: GS1Data):
    u = urlparse(s)
    parts = [unquote(p) for p in u.path.split("/") if p]
    # find first AI in path; everything before it is a custom domain path prefix
    idx = next((k for k, p in enumerate(parts) if p in AI_SPEC and k + 1 < len(parts)), None)
    if idx is None:
        result.errors.append("no GS1 key found in Digital Link path")
        return
    pairs = parts[idx:]
    for k in range(0, len(pairs) - 1, 2):
        _apply(result, pairs[k], pairs[k + 1])
    for ai, values in parse_qs(u.query).items():
        if ai in AI_SPEC and values:
            _apply(result, ai, values[0])


def parse(raw: str) -> GS1Data:
    result = GS1Data(raw=raw or "")
    s = (raw or "").strip()
    if not s:
        result.errors.append("empty code")
        return result
    if s.lower().startswith(("http://", "https://")):
        result.source_format = "digital_link"
        _parse_digital_link(s, result)
    elif s.startswith("("):
        result.source_format = "bracketed"
        _parse_bracketed(s, result)
    elif s[:2].isdigit() or s.startswith("]"):
        result.source_format = "element_string"
        _parse_element_string(s, result)
    else:
        result.errors.append("not a GS1 code (plain text or proprietary QR)")
    if result.gtin:
        result.gtin_valid = gtin_check_digit_ok(result.gtin)
        if not result.gtin_valid:
            result.errors.append("GTIN check digit is wrong")
    return result


def to_digital_link(gtin: str, lot: str, serial: str, expiry_yymmdd: str,
                    domain: str = "https://id.mediproof.example") -> str:
    return f"{domain}/01/{gtin}/10/{lot}/21/{serial}?17={expiry_yymmdd}"
