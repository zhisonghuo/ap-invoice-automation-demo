"""Put the demo back to its starting point, so that the test set can run again.

  python tools/reset_demo.py          show what would change, change nothing
  python tools/reset_demo.py --yes    do it

Touches only what the test set created: open bills with a test invoice number and supplier, the demo purchase
orders, rows and log entries of files named T1..T8, and those files. Anything else is listed and left alone.
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

if str(Path(__file__).resolve().parent.parent) not in sys.path:  # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import demo_env, seed_xero  # noqa: E402

REMOVE = {"AUTHORISED": "VOIDED", "SUBMITTED": "DELETED", "DRAFT": "DELETED"}
# Xero answers a repeated idempotency key with the old bill, even when that bill was voided. The documentation says
# for 6 minutes; on 2026-12-13 it still did so after more than 8.
KEY_LIFETIME = timedelta(minutes=20)


def bills_to_remove(bills: list[dict], cases: list[dict]) -> tuple[list[tuple[dict, str]], list[dict]]:
    """Bills to void or delete with their new status, and paid bills (Xero does not let these be voided)."""
    known = {(c["invoice_number"], c["supplier"]) for c in cases}
    mine = [b for b in bills if b["Type"] == "ACCPAY" and (b["InvoiceNumber"], b["Contact"]["Name"]) in known]
    return [(b, REMOVE[b["Status"]]) for b in mine if b["Status"] in REMOVE], [b for b in mine if b["Status"] == "PAID"]


def pos_to_reopen(pos: list[dict], numbers: set[str]) -> tuple[list[dict], list[dict]]:
    mine = [p for p in pos if p["PurchaseOrderNumber"] in numbers and p["Status"] != "AUTHORISED"]
    return [p for p in mine if p["Status"] != "DELETED"], [p for p in mine if p["Status"] == "DELETED"]


def split_rows(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    mine = [r for r in rows if demo_env.case_of_file(demo_env.file_name(r))]
    return mine, [r for r in rows if r not in mine]


def seconds_to_wait(entries: list[dict], now: datetime) -> int:
    used = [e["at"] for e in entries if e["step"] in ("Posted", "Write-back failed")]
    return max(0, int((max(used) + KEY_LIFETIME - now).total_seconds())) if used else 0


def main(argv: list[str]) -> int:
    do_it, demo, cases = "--yes" in argv, demo_env.Demo(), demo_env.expected_cases()
    data = seed_xero.load_data()
    void, paid = bills_to_remove(demo.bills(sorted({c["invoice_number"] for c in cases})), cases)
    pos = seed_xero._get_all(demo.xero, "PurchaseOrders", "PurchaseOrders")
    reopen, deleted = pos_to_reopen(pos, {p["number"] for p in data["purchaseOrders"]})
    missing = {p["number"] for p in data["purchaseOrders"]} - {p["PurchaseOrderNumber"] for p in pos}
    rows, other_rows = split_rows(demo.rows())
    logs = {r["zhisong_invoiceid"]: demo.logs(r["zhisong_invoiceid"]) for r in rows}
    files = demo.files()
    mine = [f for f in files if demo_env.case_of_file(f["name"])]

    for b, new in void:
        print(f"bill   {b['InvoiceNumber']:<10} {b['Total']:>9.2f}  {b['Status']} -> {new}")
    for p in reopen:
        print(f"order  {p['PurchaseOrderNumber']:<10} {p['Status']} -> AUTHORISED")
    for number in sorted(missing):
        print(f"order  {number:<10} missing -> created")
    for r in rows:
        print(f"row    {demo_env.case_of_file(demo_env.file_name(r))} {r['zhisong_invoicenumber'] or 'no number':<12} {demo.status(r)}, {len(logs[r['zhisong_invoiceid']])} log entries -> deleted"
              + ("  (its open Teams card stops working)" if demo.status(r) == "Awaiting approval" else ""))
    for f in mine:
        print(f"file   {f['folder']}/{f['name']} -> recycle bin")
    for text in ([f"paid bill {b['InvoiceNumber']}: remove the payment in Xero first" for b in paid]
                 + [f"deleted order {p['PurchaseOrderNumber']}: Xero cannot open it again" for p in deleted]
                 + [f"row {r.get('zhisong_name')}" for r in other_rows] + [f"file {f['folder']}/{f['name']}" for f in files if f not in mine]):
        print(f"LEFT ALONE  {text}")
    if not do_it:
        print("Nothing was changed. Add --yes to do this.")
        return 0
    if paid or deleted:
        print("Stopped: solve the bills or orders above first.")
        return 1

    for b, new in void:
        demo.xero_status("Invoices", b["InvoiceID"], new)
    for p in reopen:
        demo.xero_status("PurchaseOrders", p["PurchaseOrderID"], "AUTHORISED")
    if missing:  # the Demo Company was reset by Xero
        seed_xero.seed(demo.xero, data, demo.env["SUPPLIER_INBOX"])
    for invoice_id, entries in logs.items():
        for entry in entries:
            demo.dv.call("DELETE", f"zhisong_invoicedecisionlogs({entry['id']})")
        demo.dv.call("DELETE", f"zhisong_invoices({invoice_id})")
    for f in mine:
        demo.delete_file(f["id"])
    print(f"done: {len(void)} bills, {len(reopen) + len(missing)} orders, {len(rows)} rows, {len(mine)} files")
    wait = seconds_to_wait([entry for entries in logs.values() for entry in entries], datetime.now(timezone.utc))
    if wait:
        print(f"waiting {wait} s: Xero still remembers the last bill", flush=True)
        time.sleep(wait)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
