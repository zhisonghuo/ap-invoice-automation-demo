"""One function per reason code. Each takes the parsed context and returns a list of reasons
({code, rule, detail}); an empty list means the rule passed. Rules never raise on missing data:
a missing value is a reason (LOW_CONFIDENCE, SUMS_MISMATCH, PO_NOT_FOUND, GST_NO_MISSING)."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .models import CENT, abn_digits, abn_is_valid, money, normalize_invoice_number, number, parse_date

# Fields the LOW_CONFIDENCE rule checks. Supplier name is display-only (suppliers are matched
# on ABN), and Document Intelligence scores correctly-read names as low as 0.41.
KEY_FIELDS = ["supplierTaxNumber", "invoiceNumber", "invoiceDate", "poNumber", "total", "gst"]
OWN_CODE_WHEN_EMPTY = {"supplierTaxNumber", "poNumber"}  # GST_NO_MISSING and PO_NOT_FOUND
SUM_TOLERANCE = Decimal("0.02")  # the same as the flow that posts to Xero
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
    # A confidence without a value says nothing: an empty field is as bad as an unreadable one.
    empty = {f for f in KEY_FIELDS if f not in OWN_CODE_WHEN_EMPTY and ctx.invoice.get(f) in (None, "")}
    low = [f for f in KEY_FIELDS if f in empty or conf.get(f) is None or float(conf[f]) < minimum]
    if not low:
        return []
    shown = ", ".join(f"{f} missing" if f in empty or conf.get(f) is None else f"{f} {conf[f]:.2f}" for f in low)
    return [reason("LOW_CONFIDENCE", "Key fields read with confidence >= " f"{minimum:.2f}", shown)]


def duplicate(ctx: Context) -> list:
    if not ctx.abn:
        return []
    number_ = normalize_invoice_number(ctx.invoice.get("invoiceNumber"))
    total = money(ctx.invoice.get("total"))
    inv_date = parse_date(ctx.invoice.get("invoiceDate"))
    window = int(ctx.settings["duplicateWindowDays"])
    earlier = [p for p in ctx.prior
               if abn_digits(p.get("supplierTaxNumber")) == ctx.abn and str(p.get("status", "")).lower() != "rejected"]
    for p in earlier:
        if number_ and normalize_invoice_number(p.get("invoiceNumber")) == number_:
            return [reason("DUPLICATE", "Same supplier and invoice number already received",
                           f"matches {p.get('invoiceNumber')} ({p.get('status')})")]
    # Another number with the same total can be a copy, or simply the next monthly fee: a person decides.
    for p in earlier:
        p_date = parse_date(p.get("invoiceDate"))
        if (total is not None and money(p.get("total")) == total and inv_date and p_date
                and abs((inv_date - p_date).days) <= window):
            return [reason("SAME_TOTAL", f"No other invoice with the same total within {window} days",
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


def _text(value) -> str:
    return " ".join(str(value or "").split()).lower()


def _po_lines(ctx: Context, line: dict) -> list:
    """All PO lines for this invoice line: the same item code or, without a code on one side, the same description."""
    code, desc = _text(line.get("itemCode")), _text(line.get("description"))
    found = []
    for pl in ctx.po.get("lines") or []:
        po_code = _text(pl.get("itemCode"))
        if code == po_code if code and po_code else desc and desc == _text(pl.get("description")):
            found.append(pl)
    return found


def order_lines(ctx: Context) -> list:
    """Every invoice line against the PO: is it on the order, at what price, and how many in total."""
    missing, prices, invoiced = [], [], {}
    for line in ctx.lines:
        name = line.get("itemCode") or line.get("description") or "line without a name"
        price, qty = number(line.get("unitPrice")), number(line.get("quantity"))
        found = _po_lines(ctx, line) if ctx.po_usable() else []
        if ctx.po_usable():
            if not found:
                missing.append(reason("LINE_NOT_ON_PO", "Every line is on the PO", f"{name}: not on {ctx.invoice.get('poNumber')}"))
            elif price is None or qty is None:
                missing.append(reason("LINE_NOT_ON_PO", "Every line can be compared with the PO",
                                      f"{name}: {'unit price' if price is None else 'quantity'} missing"))
        reference = number(found[0].get("unitPrice")) if found else number(ctx.item_prices.get(line.get("itemCode") or ""))
        if price is not None and reference is not None and price > reference * ctx.tol():
            pct = f" (+{(price / reference - 1) * 100:.1f}%)" if reference > 0 else ""
            prices.append(reason("PRICE_VARIANCE", f"Unit price within {ctx.settings['priceTolerancePct']}% of PO",
                                 f"{name}: {_price(price)} vs {_price(reference)}{pct}"))
        if found and qty is not None:
            key = tuple(id(pl) for pl in found)  # two invoice lines for one item count together
            _, ordered, so_far = invoiced.get(key, (name, sum((number(pl.get("quantity")) or 0 for pl in found), Decimal(0)), Decimal(0)))
            invoiced[key] = (name, ordered, so_far + qty)
    over = [reason("QTY_OVER", "Quantity not above PO", f"{name}: {_quantity(qty)} vs {_quantity(ordered)} ordered")
            for name, ordered, qty in invoiced.values() if qty > ordered]
    return missing + prices + over


def _price(value: Decimal) -> str:
    """At least two decimals, more when the price has them."""
    return str(money(value)) if money(value) == value else f"{value.normalize():f}"


def _quantity(value: Decimal) -> str:
    return f"{value.normalize():f}"


def sums(ctx: Context) -> list:
    """The amounts must fit together, otherwise Xero could not take the bill as it is on the paper."""
    out = []

    def add(detail: str) -> None:
        out.append(reason("SUMS_MISMATCH", "Lines, subtotal, GST and total fit together", detail))

    subtotal, tax, total = (money(ctx.invoice.get(f)) for f in ("subtotal", "gst", "total"))
    absent = [f for f, v in (("subtotal", subtotal), ("gst", tax), ("total", total)) if v is None]
    if absent:
        add(", ".join(f"{f} missing" for f in absent))
    elif abs(subtotal + tax - total) > SUM_TOLERANCE:
        add(f"subtotal {subtotal} + GST {tax} is not the total {total}")
    if not ctx.lines:
        add("no lines on the invoice")
        return out
    amounts = [money(line.get("amount")) for line in ctx.lines]
    for line, amount in zip(ctx.lines, amounts):
        price, qty = number(line.get("unitPrice")), number(line.get("quantity"))
        if None not in (price, qty, amount) and abs(price * qty - amount) > SUM_TOLERANCE:
            name = line.get("itemCode") or line.get("description") or "line without a name"
            add(f"{name}: {_quantity(qty)} x {_price(price)} is not {amount}")
    added = sum((a for a in amounts if a is not None), Decimal(0))
    if subtotal is not None and abs(added - subtotal) > SUM_TOLERANCE:
        add(f"lines add up to {added}, subtotal is {subtotal}")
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
        expected = subtotal * number(ctx.settings["gstRate"])  # not rounded, like the flow that posts to Xero
        if abs(tax - expected) > number(ctx.settings["gstRoundingTolerance"]):
            out.append(reason("GST_MISMATCH", f"GST = {number(ctx.settings['gstRate']) * 100:g}% of subtotal",
                              f"GST {tax} vs expected {money(expected)} on subtotal {subtotal}"))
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


ALL_RULES = [low_confidence, duplicate, po_found, order_lines, sums, gst, limits]
