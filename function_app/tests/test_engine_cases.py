"""The eight test invoices (DESIGN section 5) through the rules engine.

Requests are built from the same files the demo uses: test-set/expected.csv (expected outcome),
tools/invoice_cases.json (invoice lines), test-set/po_map.json (POs read back from Xero),
tools/seed_data.json (supplier ABNs, item prices) and the real Document Intelligence
confidences in proof/di-probe-2026-12-11.txt.
"""
import csv
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from ap_rules import engine

ROOT = Path(__file__).resolve().parents[2]
DI_TO_CONTRACT = {"VendorTaxId": "supplierTaxNumber", "InvoiceId": "invoiceNumber", "InvoiceDate": "invoiceDate",
                  "PurchaseOrder": "poNumber", "InvoiceTotal": "total", "TotalTax": "gst", "VendorName": "supplierName"}
SETTINGS = {"minConfidence": 0.80, "priceTolerancePct": 2, "duplicateWindowDays": 30,
            "gstRate": 0.10, "gstRoundingTolerance": 0.05, "approverLimit": 5000}


def _load(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def di_confidences() -> dict:
    out, cur = {}, None
    for line in (ROOT / "proof" / "di-probe-2026-12-11.txt").read_text(encoding="utf-8").splitlines():
        if line.strip().endswith(".pdf"):
            cur = line.strip()[:-4]
            out[cur] = {}
        m = re.match(r"\s+(\w+)\s+([\d.]+)\s", line)
        if cur and m and m.group(1) in DI_TO_CONTRACT:
            out[cur][DI_TO_CONTRACT[m.group(1)]] = float(m.group(2))
    return out


def build_requests() -> list[tuple[dict, dict]]:
    cases = _load("tools/invoice_cases.json")["cases"]
    seed = _load("tools/seed_data.json")
    po_map = _load("test-set/po_map.json")
    with open(ROOT / "test-set" / "expected.csv", newline="", encoding="utf-8") as f:
        expected = {r["case"]: r for r in csv.DictReader(f)}
    suppliers = {s["slug"]: s for s in seed["suppliers"]}
    item_prices = {i["code"]: float(i["purchasePrice"]) for i in seed["items"]}
    conf = di_confidences()
    prior, out = [], []
    for case in cases:
        rate = Decimal(case.get("gstRate", "0.10"))
        lines = []
        for l in case["lines"]:
            amount = (Decimal(str(l["quantity"])) * Decimal(l["unitPrice"])).quantize(Decimal("0.01"))
            lines.append({"description": l.get("description", ""), "itemCode": l.get("itemCode", ""),
                          "quantity": l["quantity"], "unitPrice": float(l["unitPrice"]), "amount": float(amount)})
        subtotal = sum(Decimal(str(l["amount"])) for l in lines)
        gst = sum((Decimal(str(l["amount"])) * rate).quantize(Decimal("0.01")) for l in lines)
        sup = suppliers[case["supplier"]]
        abn = sup["abn"]
        invoice = {"supplierName": sup["name"], "supplierTaxNumber": f"{abn[:2]} {abn[2:5]} {abn[5:8]} {abn[8:]}",
                   "invoiceNumber": case["invoiceNumber"], "invoiceDate": case["invoiceDate"],
                   "poNumber": case["poNumber"], "currency": "AUD", "subtotal": float(subtotal), "gst": float(gst),
                   "total": float(subtotal + gst), "lines": lines, "fieldConfidence": conf[case["case"]]}
        req = {"invoice": invoice, "po": po_map.get(case["poNumber"]), "itemPrices": item_prices,
               "priorInvoices": list(prior), "settings": SETTINGS}
        exp = expected[case["case"]]
        out.append((req, exp))
        prior.append({"supplierTaxNumber": abn, "invoiceNumber": case["invoiceNumber"], "total": invoice["total"],
                      "invoiceDate": case["invoiceDate"], "status": exp["expected_final_status"]})
    return out


REQUESTS = build_requests()


@pytest.mark.parametrize("req,exp", REQUESTS, ids=[e["case"] for _, e in REQUESTS])
def test_case_routes_as_designed(req, exp):
    res = engine.validate(req)
    got_codes = sorted(r["code"] for r in res["reasons"])
    want_codes = sorted(c for c in exp["expected_codes"].split(";") if c)
    want_level = 0 if exp["expected_route"] in ("post", "auto_reject") else (2 if "OVER_LIMIT" in want_codes else 1)
    assert (res["route"], res["approverLevel"], got_codes) == (exp["expected_route"], want_level, want_codes)
    assert Decimal(str(req["invoice"]["total"])) == Decimal(exp["total"])
