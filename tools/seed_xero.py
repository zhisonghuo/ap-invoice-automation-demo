"""Load the demo suppliers, items and purchase orders into the Xero Demo Company.

  python tools/seed_xero.py           create whatever is missing (safe to re-run), then write test-set/po_map.json
  python tools/seed_xero.py --verify  list PO-9001..PO-9006 as Xero has them

Matching is by supplier name, item code and PO number, so a second run creates nothing.
The Xero Demo Company resets itself every 28 days; just run this again after a reset.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

try:
    from tools import envfile
except ImportError:  # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from tools import envfile

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "tools" / "seed_data.json"
PO_MAP_FILE = ROOT / "test-set" / "po_map.json"
API_BASE = "https://api.xero.com/api.xro/2.0/"
GST_RATE = Decimal("0.10")
CENT = Decimal("0.01")
ABN_WEIGHTS = [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19]


def load_data(path: Path = DATA_FILE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def abn_is_valid(abn: str) -> bool:
    digits = [int(c) for c in abn if c.isdigit()]
    if len(digits) != 11:
        return False
    digits[0] -= 1
    return sum(d * w for d, w in zip(digits, ABN_WEIGHTS)) % 89 == 0


def supplier_email(slug: str, supplier_inbox: str) -> str:
    local, domain = supplier_inbox.split("@", 1)
    return f"{local}+{slug}@{domain}"


def contact_payload(supplier: dict, supplier_inbox: str) -> dict:
    a = supplier["address"]
    return {
        "Name": supplier["name"],
        "TaxNumber": supplier["abn"],
        "EmailAddress": supplier_email(supplier["slug"], supplier_inbox),
        "Addresses": [{"AddressType": "STREET", "AddressLine1": a["line1"], "City": a["city"],
                       "Region": a["region"], "PostalCode": a["postalCode"], "Country": "Australia"}],
    }


def item_payload(item: dict, tax_type: str) -> dict:
    return {
        "Code": item["code"],
        "Name": item["name"],
        "IsPurchased": True,
        "PurchaseDescription": item["name"],
        "PurchaseDetails": {"UnitPrice": float(item["purchasePrice"]), "AccountCode": item["accountCode"],
                            "TaxType": tax_type},
    }


def _line_amount(line: dict) -> Decimal:
    return (Decimal(str(line["quantity"])) * Decimal(line["unitPrice"])).quantize(CENT, ROUND_HALF_UP)


def po_totals(po: dict) -> tuple[Decimal, Decimal, Decimal]:
    """Subtotal, GST and total; GST is rounded per line, as Xero does."""
    subtotal = sum((_line_amount(l) for l in po["lines"]), Decimal("0.00"))
    gst = sum(((_line_amount(l) * GST_RATE).quantize(CENT, ROUND_HALF_UP) for l in po["lines"]), Decimal("0.00"))
    return subtotal, gst, subtotal + gst


def po_payload(po: dict, contact_id: str, po_date: str, data: dict) -> dict:
    items = {i["code"]: i for i in data["items"]}
    lines = []
    for l in po["lines"]:
        item = items.get(l.get("itemCode"))
        line = {
            "Description": item["name"] if item else l["description"],
            "Quantity": l["quantity"],
            "UnitAmount": float(l["unitPrice"]),
            "AccountCode": item["accountCode"] if item else l["accountCode"],
            "TaxType": data["taxType"],
        }
        if item:
            line["ItemCode"] = item["code"]
        lines.append(line)
    delivery = (date.fromisoformat(po_date) + timedelta(days=21)).isoformat()
    return {
        "PurchaseOrderNumber": po["number"],
        "Contact": {"ContactID": contact_id},
        "Date": po_date,
        "DeliveryDate": delivery,
        "LineAmountTypes": "Exclusive",
        "Status": "AUTHORISED",
        "Reference": "Demo data",
        "LineItems": lines,
    }


def _get_all(session, resource: str, key: str, extra: str = "") -> list[dict]:
    """GET every page of a Xero collection (100 per page)."""
    out: list[dict] = []
    page = 1
    while True:
        r = session.get(f"{API_BASE}{resource}?page={page}{extra}", timeout=60)
        r.raise_for_status()
        batch = r.json().get(key, [])
        out.extend(batch)
        if len(batch) < 100:
            return out
        page += 1


def _put(session, resource: str, key: str, payload: dict) -> dict:
    r = session.put(f"{API_BASE}{resource}", json={key: [payload]}, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"PUT {resource} failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json()[key][0]


def seed(session, data: dict, supplier_inbox: str, today: date | None = None) -> dict[str, int]:
    created = {"contacts": 0, "items": 0, "purchaseOrders": 0}
    po_date = (today or date.today()) - timedelta(days=14)

    contacts = {c["Name"]: c["ContactID"] for c in _get_all(session, "Contacts", "Contacts", "&summaryOnly=true")}
    for s in data["suppliers"]:
        if s["name"] not in contacts:
            contacts[s["name"]] = _put(session, "Contacts", "Contacts", contact_payload(s, supplier_inbox))["ContactID"]
            created["contacts"] += 1
            print(f"created: contact {s['name']}")

    existing_items = {i["Code"] for i in _get_all(session, "Items", "Items")}
    for item in data["items"]:
        if item["code"] not in existing_items:
            _put(session, "Items", "Items", item_payload(item, data["taxType"]))
            created["items"] += 1
            print(f"created: item {item['code']}")

    existing_pos = {p["PurchaseOrderNumber"] for p in _get_all(session, "PurchaseOrders", "PurchaseOrders")}
    names = {s["slug"]: s["name"] for s in data["suppliers"]}
    for po in data["purchaseOrders"]:
        if po["number"] not in existing_pos:
            _put(session, "PurchaseOrders", "PurchaseOrders",
                 po_payload(po, contacts[names[po["supplier"]]], po_date.isoformat(), data))
            created["purchaseOrders"] += 1
            print(f"created: purchase order {po['number']}")
    return created


def build_po_map(session, data: dict) -> dict:
    """PO number -> what the rules engine needs, read back from Xero."""
    wanted = {p["number"] for p in data["purchaseOrders"]}
    suppliers = {s["name"]: s for s in data["suppliers"]}
    result = {}
    for po in _get_all(session, "PurchaseOrders", "PurchaseOrders"):
        if po["PurchaseOrderNumber"] not in wanted:
            continue
        full = session.get(f"{API_BASE}PurchaseOrders/{po['PurchaseOrderID']}", timeout=60).json()["PurchaseOrders"][0]
        contact = full["Contact"]["Name"]
        result[full["PurchaseOrderNumber"]] = {
            "poNumber": full["PurchaseOrderNumber"],
            "status": full["Status"],
            "date": full.get("DateString", "")[:10],
            "contactName": contact,
            "contactTaxNumber": suppliers.get(contact, {}).get("abn", ""),
            "subtotal": f"{Decimal(str(full['SubTotal'])):.2f}",
            "gst": f"{Decimal(str(full['TotalTax'])):.2f}",
            "total": f"{Decimal(str(full['Total'])):.2f}",
            "lines": [{"itemCode": li.get("ItemCode", ""), "description": li["Description"],
                       "quantity": li["Quantity"], "unitPrice": f"{Decimal(str(li['UnitAmount'])):.2f}"}
                      for li in full["LineItems"]],
        }
    return dict(sorted(result.items()))


def main(argv: list[str] | None = None) -> int:
    from tools.xero_auth import get_session  # needs the network; imported here so tests stay offline

    parser = argparse.ArgumentParser(description="Seed the Xero Demo Company")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    data = load_data()
    session, _ = get_session()
    if not args.verify:
        created = seed(session, data, envfile.read()["SUPPLIER_INBOX"])
        print(f"created this run: {created}")
    po_map = build_po_map(session, data)
    PO_MAP_FILE.parent.mkdir(exist_ok=True)
    PO_MAP_FILE.write_text(json.dumps(po_map, indent=2) + "\n", encoding="utf-8")
    for n, po in po_map.items():
        print(f"{n}  {po['status']:<10} {po['contactName']:<40} lines={len(po['lines'])}  total={po['total']}")
    print(f"wrote {PO_MAP_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
