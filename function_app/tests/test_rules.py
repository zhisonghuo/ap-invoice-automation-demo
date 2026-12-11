"""One 'fires' and one 'does not fire' test per reason code, plus the plan's Review Focus cases."""
import copy
import hashlib

import pytest

from ap_rules import engine, models

ABN = "64615248108"          # checksum-valid, fictional
OTHER_ABN = "78967729802"
KEY_FIELDS = ["supplierTaxNumber", "invoiceNumber", "invoiceDate", "poNumber", "total", "gst"]


def base_request() -> dict:
    """A clean invoice that matches its PO exactly (like T1)."""
    return {
        "invoice": {
            "supplierName": "Harbourline Office Supplies Pty Ltd",
            "supplierTaxNumber": "64 615 248 108",
            "invoiceNumber": "INV-1001",
            "invoiceDate": "2026-12-01",
            "poNumber": "PO-9001",
            "currency": "AUD",
            "subtotal": 661.00,
            "gst": 66.10,
            "total": 727.10,
            "lines": [
                {"description": "A4 copy paper", "itemCode": "PAPER-A4", "quantity": 10, "unitPrice": 42.50, "amount": 425.00},
                {"description": "Toner", "itemCode": "TONER-BLK", "quantity": 2, "unitPrice": 118.00, "amount": 236.00},
            ],
            "fieldConfidence": {f: 0.95 for f in KEY_FIELDS},
        },
        "po": {
            "poNumber": "PO-9001", "status": "AUTHORISED",
            "contactName": "Harbourline Office Supplies Pty Ltd", "contactTaxNumber": ABN,
            "subtotal": "661.00", "total": "727.10",
            "lines": [{"itemCode": "PAPER-A4", "description": "A4 copy paper", "quantity": 10, "unitPrice": "42.50"},
                      {"itemCode": "TONER-BLK", "description": "Toner", "quantity": 2, "unitPrice": "118.00"}],
        },
        "itemPrices": {"PAPER-A4": 42.50, "TONER-BLK": 118.00},
        "priorInvoices": [],
        "settings": {"minConfidence": 0.80, "priceTolerancePct": 2, "duplicateWindowDays": 30,
                     "gstRate": 0.10, "gstRoundingTolerance": 0.05, "approverLimit": 5000},
    }


def codes(req: dict) -> list[str]:
    return [r["code"] for r in engine.validate(req)["reasons"]]


def test_clean_invoice_posts():
    res = engine.validate(base_request())
    assert res["result"] == "pass"
    assert (res["route"], res["approverLevel"], res["reasons"]) == ("post", 0, [])
    assert res["rulesVersion"] == "1.0.0"


# ---------- LOW_CONFIDENCE ----------
def test_low_confidence_fires_below_threshold():
    req = base_request()
    req["invoice"]["fieldConfidence"]["invoiceDate"] = 0.26
    assert codes(req) == ["LOW_CONFIDENCE"]
    assert "invoiceDate" in engine.validate(req)["reasons"][0]["detail"]


def test_low_confidence_ignores_supplier_name_confidence():
    req = base_request()
    req["invoice"]["fieldConfidence"]["supplierName"] = 0.41
    assert codes(req) == []


def test_low_confidence_at_threshold_passes():
    req = base_request()
    req["invoice"]["fieldConfidence"]["total"] = 0.80
    assert codes(req) == []


# ---------- DUPLICATE ----------
def test_duplicate_fires_on_same_abn_and_number():
    req = base_request()
    req["priorInvoices"] = [{"supplierTaxNumber": ABN, "invoiceNumber": "INV-1001", "total": 727.10,
                             "invoiceDate": "2026-12-01", "status": "Posted"}]
    res = engine.validate(req)
    assert codes(req) == ["DUPLICATE"]
    assert (res["route"], res["approverLevel"]) == ("auto_reject", 0)


def test_duplicate_fires_on_same_abn_and_total_within_window():
    req = base_request()
    req["priorInvoices"] = [{"supplierTaxNumber": ABN, "invoiceNumber": "INV-0999", "total": 727.10,
                             "invoiceDate": "2026-11-20", "status": "Posted"}]
    assert codes(req) == ["DUPLICATE"]


def test_same_total_outside_window_is_not_duplicate():
    req = base_request()
    req["priorInvoices"] = [{"supplierTaxNumber": ABN, "invoiceNumber": "INV-0900", "total": 727.10,
                             "invoiceDate": "2026-09-01", "status": "Posted"}]
    assert codes(req) == []


def test_other_supplier_same_number_is_not_duplicate():
    req = base_request()
    req["priorInvoices"] = [{"supplierTaxNumber": OTHER_ABN, "invoiceNumber": "INV-1001", "total": 50,
                             "invoiceDate": "2026-12-01", "status": "Posted"}]
    assert codes(req) == []


@pytest.mark.parametrize("variant", ["INV-0042", "inv 0042", "INV0042", "Inv. #0042", "0042"])
def test_invoice_number_variants_are_duplicates(variant):
    req = base_request()
    req["invoice"]["invoiceNumber"] = "INV-0042"
    req["priorInvoices"] = [{"supplierTaxNumber": ABN, "invoiceNumber": variant, "total": 1,
                             "invoiceDate": "2026-12-01", "status": "Posted"}]
    assert codes(req) == ["DUPLICATE"]


def test_rejected_prior_invoice_is_not_duplicate():
    req = base_request()
    req["priorInvoices"] = [{"supplierTaxNumber": ABN, "invoiceNumber": "INV-1001", "total": 727.10,
                             "invoiceDate": "2026-12-01", "status": "Rejected"}]
    assert codes(req) == []


# ---------- PO_NOT_FOUND / PO_CLOSED ----------
def test_po_not_found_when_po_missing():
    req = base_request()
    req["invoice"]["poNumber"] = "PO-9999"
    req["po"] = None
    assert codes(req) == ["PO_NOT_FOUND"]


def test_po_of_another_supplier_is_not_found():
    req = base_request()
    req["po"]["contactTaxNumber"] = OTHER_ABN
    res = engine.validate(req)
    assert codes(req) == ["PO_NOT_FOUND"]
    assert "another supplier" in res["reasons"][0]["detail"]


def test_po_closed_when_not_authorised():
    req = base_request()
    req["po"]["status"] = "BILLED"
    assert codes(req) == ["PO_CLOSED"]


# ---------- PRICE_VARIANCE / QTY_OVER ----------
def test_price_variance_fires_above_tolerance():
    req = base_request()
    line = req["invoice"]["lines"][1]
    line["unitPrice"], line["amount"] = 123.90, 247.80         # toner +5%, PO total still within 2%
    req["invoice"].update(subtotal=672.80, gst=67.28, total=740.08)
    assert codes(req) == ["PRICE_VARIANCE"]


def test_price_within_tolerance_passes():
    req = base_request()
    line = req["invoice"]["lines"][0]
    line["unitPrice"], line["amount"] = 43.35, 433.50          # +2% exactly
    req["invoice"].update(subtotal=669.50, gst=66.95, total=736.45)
    assert codes(req) == []


def test_price_variance_uses_item_price_when_line_not_on_po():
    req = base_request()
    req["invoice"]["lines"].append({"description": "Sanitiser", "itemCode": "SANITISER", "quantity": 1,
                                    "unitPrice": 15.00, "amount": 15.00})
    req["itemPrices"]["SANITISER"] = 12.75
    req["po"]["subtotal"] = "700.00"
    req["invoice"].update(subtotal=676.00, gst=67.60, total=743.60)
    assert codes(req) == ["PRICE_VARIANCE"]


def test_description_only_line_matches_po_line_by_description():
    req = base_request()
    req["invoice"]["lines"] = [{"description": "Network upgrade project (fixed fee)", "itemCode": "",
                                "quantity": 1, "unitPrice": 661.00, "amount": 661.00}]
    req["po"]["lines"] = [{"itemCode": "", "description": "Network upgrade project (fixed fee)",
                           "quantity": 1, "unitPrice": "661.00"}]
    assert codes(req) == []


def test_qty_over_fires_when_more_than_ordered():
    req = base_request()
    line = req["invoice"]["lines"][1]
    line["quantity"], line["amount"] = 3, 354.00
    req["invoice"].update(subtotal=779.00, gst=77.90, total=856.90)
    assert "QTY_OVER" in codes(req)


def test_partial_quantity_passes():
    req = base_request()
    line = req["invoice"]["lines"][0]
    line["quantity"], line["amount"] = 5, 212.50
    req["invoice"].update(subtotal=448.50, gst=44.85, total=493.35)
    assert codes(req) == []


# ---------- GST_MISMATCH / GST_NO_MISSING ----------
def test_gst_mismatch_fires_at_15_percent():
    req = base_request()
    req["invoice"].update(gst=99.15, total=760.15)
    assert codes(req) == ["GST_MISMATCH"]


def test_gst_within_rounding_tolerance_passes():
    req = base_request()
    req["invoice"].update(gst=66.14, total=727.14)
    assert codes(req) == []


def test_gst_float_noise_not_mismatch():
    req = base_request()
    req["po"] = None
    req["invoice"]["poNumber"] = ""
    req["invoice"].update(subtotal=0.1 + 0.2, gst=0.03, total=0.33, lines=[])
    assert "GST_MISMATCH" not in codes(req)


def test_gst_no_missing_when_abn_empty():
    req = base_request()
    req["invoice"]["supplierTaxNumber"] = ""
    assert "GST_NO_MISSING" in codes(req)


def test_gst_no_missing_when_abn_fails_checksum():
    req = base_request()
    req["invoice"]["supplierTaxNumber"] = "75 906 083 122"     # a misread ABN
    req["po"]["contactTaxNumber"] = "75906083122"
    assert codes(req) == ["GST_NO_MISSING"]


# ---------- OVER_LIMIT / PO_EXCEEDED ----------
def test_over_limit_routes_to_finance_manager():
    req = base_request()
    req["settings"]["approverLimit"] = 700
    res = engine.validate(req)
    assert codes(req) == ["OVER_LIMIT"]
    assert (res["route"], res["approverLevel"]) == ("approval", 2)


def test_at_limit_passes():
    req = base_request()
    req["settings"]["approverLimit"] = 727.10
    assert codes(req) == []


def test_po_exceeded_fires_when_subtotal_above_po():
    req = base_request()
    req["po"]["subtotal"] = "600.00"
    assert codes(req) == ["PO_EXCEEDED"]


def test_exception_routes_to_level_1():
    req = base_request()
    req["invoice"].update(gst=99.15, total=760.15)
    res = engine.validate(req)
    assert (res["result"], res["route"], res["approverLevel"]) == ("exception", "approval", 1)


# ---------- robustness and keys ----------
def test_missing_po_and_lines_returns_codes_not_error():
    req = {"invoice": {"supplierTaxNumber": None, "invoiceNumber": None, "total": None, "lines": None},
           "po": None}
    res = engine.validate(req)
    assert {"LOW_CONFIDENCE", "PO_NOT_FOUND", "GST_NO_MISSING"} <= {r["code"] for r in res["reasons"]}
    assert res["route"] == "approval"


def test_empty_request_does_not_crash():
    assert engine.validate({})["route"] == "approval"


def test_idempotency_key_uses_abn_and_normalized_number():
    expected = hashlib.sha256(f"{ABN}|1001".encode()).hexdigest()
    assert engine.validate(base_request())["idempotencyKey"] == expected
    req = base_request()
    req["invoice"]["invoiceNumber"] = "inv 1001"
    assert engine.validate(req)["idempotencyKey"] == expected


@pytest.mark.parametrize("raw,norm", [("INV-1001", "1001"), ("inv 1001", "1001"), ("BCS-20417", "BCS20417"),
                                      ("Invoice No. 77", "77"), ("INV", "INV")])
def test_normalize_invoice_number(raw, norm):
    assert models.normalize_invoice_number(raw) == norm


def test_validate_does_not_mutate_request():
    req = base_request()
    before = copy.deepcopy(req)
    engine.validate(req)
    assert req == before


@pytest.mark.parametrize("raw,cents", [(2.675, "2.68"), (0.1 + 0.2, "0.30"), ("1,126.62", "1126.62"),
                                       ("$7,800.00", "7800.00"), (None, None), ("n/a", None)])
def test_money_parses_to_cents_half_up(raw, cents):
    from decimal import Decimal
    assert models.money(raw) == (Decimal(cents) if cents else None)
