"""The eight synthetic invoices and their expected results (DESIGN section 5)."""
import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest

from tools import make_invoices

CASES = make_invoices.load_cases()
BY_ID = {c["case"]: c for c in CASES["cases"]}


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    out = tmp_path_factory.mktemp("test-set")
    make_invoices.generate(out)
    return out


def test_eight_pdfs_written(generated):
    files = sorted(p.name for p in generated.glob("T*.pdf"))
    assert files == [f"T{i}.pdf" for i in range(1, 9)]
    assert all((generated / f).read_bytes().startswith(b"%PDF") for f in files)


def test_t5_gst_is_15_percent():
    subtotal, gst, total = make_invoices.amounts(BY_ID["T5"])
    assert (subtotal, gst, total) == (Decimal("850.00"), Decimal("127.50"), Decimal("977.50"))


def test_t7_total_is_7800():
    assert make_invoices.amounts(BY_ID["T7"])[2] == Decimal("7800.00")


def test_t4_price_is_5_percent_over_po_but_po_total_not_exceeded():
    po_map = json.loads(Path(make_invoices.PO_MAP_FILE).read_text(encoding="utf-8"))
    po = po_map["PO-9003"]
    invoice_price = Decimal(BY_ID["T4"]["lines"][0]["unitPrice"])
    assert invoice_price == Decimal(po["lines"][0]["unitPrice"]) * Decimal("1.05")
    assert make_invoices.amounts(BY_ID["T4"])[0] <= Decimal(po["subtotal"]) * Decimal("1.02")


def test_clean_cases_match_their_po_exactly():
    po_map = json.loads(Path(make_invoices.PO_MAP_FILE).read_text(encoding="utf-8"))
    for case_id in ("T1", "T2", "T7", "T8"):
        case = BY_ID[case_id]
        assert make_invoices.amounts(case)[2] == Decimal(po_map[case["poNumber"]]["total"]), case_id


def test_expected_csv_matches_design_table(generated):
    with open(generated / "expected.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0].keys()) == ["case", "file", "supplier", "invoice_number", "po_number", "total",
                                    "expected_route", "expected_codes", "expected_final_status"]
    got = {r["case"]: (r["expected_route"], r["expected_codes"], r["expected_final_status"]) for r in rows}
    assert got == {
        "T1": ("post", "", "Posted"),
        "T2": ("post", "", "Posted"),
        "T3": ("auto_reject", "DUPLICATE", "Rejected"),
        "T4": ("approval", "PRICE_VARIANCE", "Posted"),
        "T5": ("approval", "GST_MISMATCH", "Query sent"),
        "T6": ("approval", "PO_NOT_FOUND", "Rejected"),
        "T7": ("approval", "OVER_LIMIT", "Posted"),
        "T8": ("approval", "LOW_CONFIDENCE", "Posted"),
    }
    t3 = next(r for r in rows if r["case"] == "T3")
    assert (t3["invoice_number"], t3["total"]) == ("inv 1001", "727.10")
    assert next(r for r in rows if r["case"] == "T7")["total"] == "7800.00"
