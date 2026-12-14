"""Parsing helpers for the rules engine: money as Decimal, normalised invoice numbers and ABNs."""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
_PREFIX = re.compile(r"^(INVOICE(NUMBER|NO)?|INV(NO)?)(?=\d)")
_ABN_WEIGHTS = [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19]


def money(value) -> Decimal | None:
    """Any number or numeric string -> Decimal rounded to cents. Floats go through str() so
    0.1 + 0.2 becomes 0.30, not 0.3000000000000000444. Returns None when missing or not a number."""
    if value is None or value == "":
        return None
    try:
        text = str(value).replace(",", "").replace("$", "").strip()  # str(2.675) == "2.675", never Decimal(2.675)
        return Decimal(text).quantize(CENT, ROUND_HALF_UP) if Decimal(text).is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def number(value) -> Decimal | None:
    """A quantity, unit price or rate as Decimal (not rounded)."""
    if value is None or value == "":
        return None
    try:
        result = Decimal(str(value).replace(",", "").replace("$", "").strip())
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def normalize_invoice_number(s) -> str:
    """'INV-0042', 'inv 0042', 'INV0042', 'Inv. #0042' -> '0042'; 'BCS-20417' -> 'BCS20417'.
    Upper-case, keep letters and digits only, then drop an INV / INVOICE / INVOICE NO prefix
    when digits follow it."""
    if not s:
        return ""
    compact = re.sub(r"[^A-Z0-9]", "", str(s).upper())
    return _PREFIX.sub("", compact) or compact


def abn_digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def abn_is_valid(s) -> bool:
    """Australian Business Number checksum: subtract 1 from the first digit, weight, sum mod 89."""
    d = [int(c) for c in abn_digits(s)]
    if len(d) != 11:
        return False
    d[0] -= 1
    return sum(w * x for w, x in zip(_ABN_WEIGHTS, d)) % 89 == 0


def parse_date(s) -> date | None:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None
