"""Seed data and Xero payloads for the demo suppliers, items and purchase orders."""
from decimal import Decimal

from tools import seed_xero

DATA = seed_xero.load_data()
INBOX = "supplier-inbox@example.com"


def test_abns_pass_the_official_checksum():
    assert all(seed_xero.abn_is_valid(s["abn"]) for s in DATA["suppliers"])
    assert not seed_xero.abn_is_valid("12345678901")


def test_supplier_email_uses_plus_addressing():
    assert seed_xero.supplier_email("redgum", INBOX) == "supplier-inbox+redgum@example.com"


def test_contact_payload_has_tax_number():
    p = seed_xero.contact_payload(DATA["suppliers"][0], INBOX)
    assert p["Name"] == "Harbourline Office Supplies Pty Ltd"
    assert p["TaxNumber"] == "64615248108"
    assert p["EmailAddress"] == "supplier-inbox+harbourline@example.com"
    assert p["Addresses"][0]["Country"] == "Australia"


def test_item_payload_is_purchase_item_with_gst():
    p = seed_xero.item_payload(DATA["items"][0], "INPUT")
    assert p["Code"] == "PAPER-A4"
    assert p["IsPurchased"] is True
    assert p["PurchaseDetails"] == {"UnitPrice": 42.5, "AccountCode": "461", "TaxType": "INPUT"}


def test_po_payload_status_authorised_and_lines_sum():
    po = DATA["purchaseOrders"][1]  # PO-9002, 3 lines
    p = seed_xero.po_payload(po, "contact-id", "2026-12-01", DATA)
    assert p["Status"] == "AUTHORISED"
    assert p["PurchaseOrderNumber"] == "PO-9002"
    assert p["LineAmountTypes"] == "Exclusive"
    assert len(p["LineItems"]) == 3
    assert all(li["TaxType"] == "INPUT" for li in p["LineItems"])
    assert seed_xero.po_totals(po) == (Decimal("1024.20"), Decimal("102.42"), Decimal("1126.62"))


def test_t7_purchase_order_totals_7800():
    po = next(p for p in DATA["purchaseOrders"] if p["number"] == "PO-9005")
    assert seed_xero.po_totals(po)[2] == Decimal("7800.00")


class FakeSession:
    """Answers GETs as if every supplier, item and PO already exists; records writes."""

    def __init__(self):
        self.writes = []

    def get(self, url, **kwargs):
        if "Contacts" in url:
            body = {"Contacts": [{"ContactID": f"c-{s['slug']}", "Name": s["name"]} for s in DATA["suppliers"]]}
        elif "Items" in url:
            body = {"Items": [{"Code": i["code"]} for i in DATA["items"]]}
        else:
            body = {"PurchaseOrders": [{"PurchaseOrderNumber": p["number"], "PurchaseOrderID": p["number"],
                                        "Status": "AUTHORISED", "Contact": {"ContactID": "x"}}
                                       for p in DATA["purchaseOrders"]]}
        return FakeResponse(body)

    def post(self, *a, **k):
        self.writes.append(("POST", a))
        return FakeResponse({})

    put = post


class FakeResponse:
    def __init__(self, body):
        self._body = body
        self.status_code = 200

    def json(self):
        return self._body

    def raise_for_status(self):
        pass


def test_seed_is_idempotent_by_name():
    s = FakeSession()
    created = seed_xero.seed(s, DATA, INBOX)
    assert created == {"contacts": 0, "items": 0, "purchaseOrders": 0}
    assert s.writes == []
