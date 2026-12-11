"""One function per reason code. Each takes the parsed context and returns a list of reasons
({code, rule, detail}); an empty list means the rule passed. Rules never raise on missing data:
a missing value is either a reason (LOW_CONFIDENCE, PO_NOT_FOUND, GST_NO_MISSING) or a skip."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .models import CENT, abn_digits, abn_is_valid, money, normalize_invoice_number, number, parse_date

# Fields the LOW_CONFIDENCE rule checks. Supplier name is display-only (suppliers are matched
# on ABN), and Document Intelligence scores correctly-read names as low as 0.41.
KEY_FIELDS = ["supplierTaxNumber", "invoiceNumber", "invoiceDate", "poNumber", "total", "gst"]
DEFAULTS = {"minConfidence": 0.80, "priceTolerancePct": 2, "duplicateWindowDays": 30,
            "gstRate": 0.10, "gstRoundingTolerance": 0.05, "approverLimit": 5000}


def reason(code: str, rule: str, detail: str) -> dict:
    return {"code": code, "rule": rule, "detail": detail}


@dataclass
class Context:
    invoice: dict
    po: dict | None
    item_prices: dict
    prior: list
    settings: dict
    abn: str = ""
    lines: list = field(default_factory=list)

    @classmethod
    def from_request(cls, req: dict) -> "Context":
        req = req or {}
        invoice = req.get("invoice") or {}
        settings = {**DEFAULTS, **{k: v for k, v in (req.get("settings") or {}).items() if v is not None}}
        return cls(invoice=invoice, po=req.get("po") or None, item_prices=req.get("itemPrices") or {},
                   prior=req.get("priorInvoices") or [], settings=settings,
                   abn=abn_digits(invoice.get("supplierTaxNumber")), lines=invoice.get("lines") or [])

    def tol(self) -> Decimal:
        return Decimal(1) + number(self.settings["priceTolerancePct"]) / 100

    def po_usable(self) -> bool:
        """PO exists and belongs to this supplier, so its lines and totals can be compared."""
        return bool(self.po) and bool(self.invoice.get("poNumber")) and (
            not self.abn or abn_digits(self.po.get("contactTaxNumber")) == self.abn)


def low_confidence(ctx: Context) -> list:
    conf = ctx.invoice.get("fieldConfidence") or {}
    minimum = float(ctx.settings["minConfidence"])
    low = [f for f in KEY_FIELDS if conf.get(f) is None or float(conf[f]) < minimum]
    if not low:
        return []
    shown = ", ".join(f"{f} {conf[f]:.2f}" if conf.get(f) is not None else f"{f} missing" for f in low)
    return [reason("LOW_CONFIDENCE", "Key fields read with confidence >= " f"{minimum:.2f}", shown)]


def duplicate(ctx: Context) -> list:
    if not ctx.abn:
        return []
    number_ = normalize_invoice_number(ctx.invoice.get("invoiceNumber"))
    total = money(ctx.invoice.get("total"))
    inv_date = parse_date(ctx.invoice.get("invoiceDate"))
    window = int(ctx.settings["duplicateWindowDays"])
    for p in ctx.prior:
        if abn_digits(p.get("supplierTaxNumber")) != ctx.abn or str(p.get("status", "")).lower() == "rejected":
            continue
        if number_ and normalize_invoice_number(p.get("invoiceNumber")) == number_:
            return [reason("DUPLICATE", "Same supplier and invoice number already received",
                           f"matches {p.get('invoiceNumber')} ({p.get('status')})")]
        p_date = parse_date(p.get("invoiceDate"))
        if (total is not None and money(p.get("total")) == total and inv_date and p_date
                and abs((inv_date - p_date).days) <= window):
            return [reason("DUPLICATE", f"Same supplier and total within {window} days",
                           f"{total} also billed on {p.get('invoiceNumber')} dated {p_date}")]
    return []


def po_found(ctx: Context) -> list:
    po_number = ctx.invoice.get("poNumber")
    if not po_number:
        return [reason("PO_NOT_FOUND", "Invoice quotes a purchase order", "no PO number on the invoice")]
    if not ctx.po:
        return [reason("PO_NOT_FOUND", "PO exists in Xero", f"{po_number} not found")]
    if ctx.abn and abn_digits(ctx.po.get("contactTaxNumber")) != ctx.abn:
        return [reason("PO_NOT_FOUND", "PO belongs to the invoicing supplier",
                       f"{po_number} belongs to another supplier ({ctx.po.get('contactName')})")]
    if str(ctx.po.get("status", "")).upper() != "AUTHORISED":
        return [reason("PO_CLOSED", "PO is open (AUTHORISED)", f"{po_number} status {ctx.po.get('status')}")]
    return []


def _po_line(ctx: Context, line: dict) -> dict | None:
    if not ctx.po_usable():
        return None
    code = (line.get("itemCode") or "").strip()
    desc = (line.get("description") or "").strip().lower()
    for pl in ctx.po.get("lines") or []:
        if code and (pl.get("itemCode") or "").strip() == code:
            return pl
        if not code and desc and (pl.get("description") or "").strip().lower() == desc:
            return pl
    return None


def price_and_quantity(ctx: Context) -> list:
    out = []
    for line in ctx.lines:
        price = money(line.get("unitPrice"))
        pl = _po_line(ctx, line)
        code = line.get("itemCode") or line.get("description") or "line"
        reference = money(pl.get("unitPrice")) if pl else money(ctx.item_prices.get(line.get("itemCode") or ""))
        if price is not None and reference is not None and price > (reference * ctx.tol()).quantize(CENT, ROUND_HALF_UP):
            pct = (price / reference - 1) * 100
            out.append(reason("PRICE_VARIANCE", f"Unit price within {ctx.settings['priceTolerancePct']}% of PO",
                              f"{code}: {price} vs {reference} (+{pct:.1f}%)"))
        qty, po_qty = number(line.get("quantity")), number(pl.get("quantity")) if pl else None
        if qty is not None and po_qty is not None and qty > po_qty:
            out.append(reason("QTY_OVER", "Quantity not above PO", f"{code}: {qty:g} vs {po_qty:g} ordered"))
    return out


def gst(ctx: Context) -> list:
    out = []
    raw = ctx.invoice.get("supplierTaxNumber")
    if not ctx.abn:
        out.append(reason("GST_NO_MISSING", "Tax invoice shows the supplier ABN", "no ABN on the invoice"))
    elif not abn_is_valid(ctx.abn):
        out.append(reason("GST_NO_MISSING", "Tax invoice shows a valid ABN", f"{raw} fails the ABN checksum"))
    subtotal, tax = money(ctx.invoice.get("subtotal")), money(ctx.invoice.get("gst"))
    if subtotal is not None and tax is not None:
        expected = (subtotal * number(ctx.settings["gstRate"])).quantize(CENT, ROUND_HALF_UP)
        if abs(tax - expected) > number(ctx.settings["gstRoundingTolerance"]):
            out.append(reason("GST_MISMATCH", f"GST = {number(ctx.settings['gstRate']) * 100:g}% of subtotal",
                              f"GST {tax} vs expected {expected} on subtotal {subtotal}"))
    return out


def limits(ctx: Context) -> list:
    out = []
    total, limit = money(ctx.invoice.get("total")), money(ctx.settings["approverLimit"])
    if total is not None and limit is not None and total > limit:
        out.append(reason("OVER_LIMIT", f"Total within approver limit {limit}", f"total {total}"))
    subtotal = money(ctx.invoice.get("subtotal"))
    po_sub = money(ctx.po.get("subtotal")) if ctx.po_usable() else None
    if subtotal is not None and po_sub is not None and subtotal > (po_sub * ctx.tol()).quantize(CENT, ROUND_HALF_UP):
        out.append(reason("PO_EXCEEDED", f"Subtotal within {ctx.settings['priceTolerancePct']}% of PO",
                          f"subtotal {subtotal} vs PO {po_sub}"))
    return out


ALL_RULES = [low_confidence, duplicate, po_found, price_and_quantity, gst, limits]
