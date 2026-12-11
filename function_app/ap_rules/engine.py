"""validate(request) -> decision. Contract: PLAN Task 7 (used by the Function app and the flows)."""
from __future__ import annotations

import hashlib

from .models import abn_digits, normalize_invoice_number
from .rules import ALL_RULES, Context

RULES_VERSION = "1.0.0"


def idempotency_key(supplier_tax_number, invoice_number) -> str:
    raw = f"{abn_digits(supplier_tax_number)}|{normalize_invoice_number(invoice_number)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def route_for(reasons: list) -> tuple[str, int]:
    codes = {r["code"] for r in reasons}
    if "DUPLICATE" in codes:
        return "auto_reject", 0
    if not codes:
        return "post", 0
    return "approval", 2 if "OVER_LIMIT" in codes else 1


def validate(request: dict) -> dict:
    ctx = Context.from_request(request)
    reasons = [r for rule in ALL_RULES for r in rule(ctx)]
    route, level = route_for(reasons)
    return {
        "result": "pass" if not reasons else "exception",
        "route": route,
        "approverLevel": level,
        "reasons": reasons,
        "idempotencyKey": idempotency_key(ctx.invoice.get("supplierTaxNumber"), ctx.invoice.get("invoiceNumber")),
        "rulesVersion": RULES_VERSION,
    }
