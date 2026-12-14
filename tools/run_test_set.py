"""Run the test invoices through the live system and compare every result with test-set/expected.csv.

  python tools/reset_demo.py --yes
  python tools/run_test_set.py                 all eight, writes docs/test-run-<date>.md
  python tools/run_test_set.py --cases T1      some of them, no report
  python tools/run_test_set.py --check         send nothing, compare what is in the system now
  Options: --minutes 60 (give up after), --note "text for the report"

Sends each PDF to the shared mailbox and then only watches. People answer the Teams cards; the script says which
button the test needs. T3 is a copy of T1, so it is sent once T1 is posted.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

if str(Path(__file__).resolve().parent.parent) not in sys.path:  # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import demo_env  # noqa: E402

TODO = {
    "T4": "AP approver: Approve",
    "T5": "AP approver: Query supplier, then Send on the email card",
    "T6": "AP approver: Reject, then Send on the email card",
    "T7": "Finance manager: Approve",
    "T8": "AP approver: compare with the PDF, correct the invoice date to 2026-12-08, then Approve",
}
SETTLE = 30  # seconds: a flow saves the status first, then moves the PDF and saves its new link
FINANCE_MANAGER, AP_APPROVER = "finance manager", "AP approver"
FOLDER = {"Posted": "Posted", "Rejected": "Rejected", "Query sent": "Inbox"}


def wants_email(case: dict) -> bool:
    return case["expected_route"] == "approval" and case["expected_final_status"] in ("Rejected", "Query sent")


def expected_codes(case: dict) -> list[str]:
    """expected.csv describes every invoice on its own. Live, the copy arrives after the original closed the purchase order."""
    return case["codes"] + (["PO_CLOSED"] if "DUPLICATE" in case["codes"] else [])


def arrived(row: dict) -> datetime:
    """When the mailbox received the email: the intake flow puts that time in front of the file name."""
    created, clock = demo_env.when(row["createdon"]), demo_env.file_name(row)[:6]
    at = created.replace(hour=int(clock[:2]), minute=int(clock[2:4]), second=int(clock[4:]), microsecond=0)
    return at if at <= created else at - timedelta(days=1)


def summarise(logs: list[dict], finance_manager: str) -> dict:
    """What the decision log says. The first completed check is the system's own decision."""
    first = next((e for e in logs if e["step"] == "Validated" and not e["name"].endswith("Failed")), None)
    asked = next((e for e in logs if e["step"] == "Approval requested"), None)
    return {"route": first["name"].split(" - ")[-1] if first else None, "codes": [c for c in first["codes"].replace(",", " ").split()] if first else [],
            "asked": None if not asked else FINANCE_MANAGER if finance_manager.lower() in asked["comment"].lower() else AP_APPROVER,
            "emailed": any(e["step"] == "Email sent" for e in logs), "corrected": any(e["step"] == "Corrected" for e in logs)}


def compare(case: dict, got: dict) -> list[tuple[str, str, str, bool]]:
    """One (check, expected, actual, passed) for everything that matters about this invoice."""
    posted = case["expected_final_status"] == "Posted"
    decision = lambda route, codes: route + (f" ({', '.join(sorted(codes))})" if codes else "")  # noqa: E731
    asked = None if case["expected_route"] != "approval" else FINANCE_MANAGER if "OVER_LIMIT" in case["codes"] else AP_APPROVER
    money = lambda totals: " + ".join(f"{t:.2f}" for t in totals) or "none"  # noqa: E731
    wanted = [
        ("first decision", decision(case["expected_route"], expected_codes(case)), decision(got["route"] or "none", got["codes"])),
        ("who was asked", asked or "nobody", got["asked"] or "nobody"),
        ("final status", case["expected_final_status"], got["status"]),
        ("bill in Xero", money([case["total"]] if posted else []), money(got["bills"])),
        ("PDF folder", FOLDER[case["expected_final_status"]], got["folder"]),
        ("email to the supplier", "sent" if wants_email(case) else "none", "sent" if got["emailed"] else "none")]
    if posted:
        wanted += [("purchase order", "BILLED", got["po"]), ("PDF on the bill", "yes", "yes" if got["attachment"] else "no")]
    if "LOW_CONFIDENCE" in case["codes"]:
        wanted.append(("value corrected", "yes", "yes" if got["corrected"] else "no"))
    return [(name, want, is_, want == is_) for name, want, is_ in wanted]


def timings(logs: list[dict], sent: datetime) -> tuple[int | None, int | None]:
    """Seconds from email to decision, and from the decision (or the person's answer) to the bill."""
    first = next((e for e in logs if e["step"] == "Validated" and not e["name"].endswith("Failed")), None)
    posted = next((e for e in logs if e["step"] == "Posted"), None)
    answer = next((e for e in reversed(logs) if e["step"] in ("Approved", "Corrected")), first)
    return (round((first["at"] - sent).total_seconds()) if first else None,
            round((posted["at"] - answer["at"]).total_seconds()) if posted and answer else None)


def finished(case: dict, status: str, logs: list[dict]) -> bool:
    if status not in ("Posted", "Rejected", "Query sent", "Write-back failed"):
        return False
    return status != case["expected_final_status"] or not wants_email(case) or any(e["step"] == "Email sent" for e in logs)


def report(results: list[tuple], date: str, note: str) -> str:
    good = sum(all(ok for *_, ok in checks) for _, checks, _ in results)
    seconds = lambda s: "" if s is None else f"{s} s"  # noqa: E731
    out = [f"# End-to-end test run, {date}", "",
           f"**{good} of {len(results)} cases pass.** Synthetic invoices, sent by email to the shared mailbox, posted to the Xero Demo Company (AU). "
           "Written by `tools/run_test_set.py`.", ""]
    out += [note, ""] if note else []
    out += ["| Case | Invoice | First decision | Final status | Bill in Xero | Email to decision | Answer to bill | Result |", "|---|---|---|---|---|---|---|---|"]
    for case, checks, (decided, billed) in results:
        is_ = {name: actual for name, _, actual, _ in checks}
        out.append(f"| {case['case']} | {case['invoice_number']} | {is_['first decision']} | {is_['final status']} | {is_['bill in Xero']} | {seconds(decided)} | {seconds(billed)} "
                   f"| {'pass' if all(ok for *_, ok in checks) else '**FAIL**'} |")
    out += ["", "*Email to decision* starts when the mailbox receives the email. It includes the mailbox check, which runs once a minute, and reading the PDF. *Answer to bill* starts at the approval or "
            "correction, or at the decision when nobody was asked.", "", "## Every check", "", "| Case | Check | Expected | Actual | |", "|---|---|---|---|---|"]
    out += [f"| {case['case']} | {name} | {want} | {is_} | {'pass' if ok else '**FAIL**'} |" for case, checks, _ in results for name, want, is_, ok in checks]
    return "\n".join(out) + "\n"


def look_up_bill(demo: demo_env.Demo, case: dict) -> dict:
    live = [b for b in demo.bills([case["invoice_number"]]) if b["Status"] not in ("VOIDED", "DELETED") and b["InvoiceNumber"] == case["invoice_number"]]
    order = demo.xero.get(f"{demo_env.XERO}PurchaseOrders/{case['po_number']}", timeout=60)
    return {"bills": [b["Total"] for b in live], "attachment": bool(live) and all(b.get("HasAttachments") for b in live),
            "po": order.json()["PurchaseOrders"][0]["Status"] if order.ok else "none"}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--minutes", type=int, default=60)
    parser.add_argument("--note", default="")
    args = parser.parse_args(argv)
    every = demo_env.expected_cases()
    cases = [c for c in every if not args.cases or c["case"] in args.cases.upper().split(",")]
    demo = demo_env.Demo()
    if not args.check and (old := [demo_env.file_name(r) for r in demo.rows() if demo_env.case_of_file(demo_env.file_name(r)) in {c["case"] for c in cases}]):
        print(f"These test invoices are still in the system: {', '.join(old)}. Run reset_demo.py --yes first.")
        return 2

    sent: set[str] = set()
    told: dict[str, str] = {}
    done: set[str] = set()

    def say(case: str, text: str) -> None:
        if told.get(case) != text:
            told[case] = text
            print(f"{datetime.now(timezone.utc):%H:%M:%S}  {case}  {text}", flush=True)

    def send(case: dict) -> None:
        sent.add(case["case"])
        demo.send_invoice(case["case"], demo_env.TEST_SET / case["file"])
        say(case["case"], "sent")

    waits_for_t1 = {"T3"} if any(c["case"] == "T1" for c in cases) else set()
    for case in cases:
        if case["case"] not in waits_for_t1 and not args.check:
            send(case)
    by_case = lambda: {demo_env.case_of_file(demo_env.file_name(r)): r for r in demo.rows()}  # noqa: E731
    rows = by_case()
    stop = time.monotonic() + args.minutes * 60
    while not args.check and len(done) < len(cases) and time.monotonic() < stop:
        time.sleep(15)
        rows = by_case()
        for case in cases:
            name, row = case["case"], rows.get(case["case"])
            if name not in sent and "T1" in done:
                send(case)
            if name in done or not row:
                continue
            logs, status = demo.logs(row["zhisong_invoiceid"]), demo.status(row)
            if finished(case, status, logs):
                done.add(name)
                say(name, f"finished: {status}")
            elif logs and logs[-1]["step"] in ("Approval requested", "Reminder", "Escalated", "Query drafted"):
                say(name, f"{status}. Waiting for a person -> {TODO.get(name, 'not expected')}" + (" (now: Send)" if logs[-1]["step"] == "Query drafted" else ""))
            else:
                say(name, status)

    if not args.check:
        time.sleep(SETTLE)
        rows = by_case()
    results = []
    for case in cases:
        row = rows.get(case["case"]) or {}
        logs = demo.logs(row["zhisong_invoiceid"]) if row else []
        path = (row.get("zhisong_pdfurl") or "").split("/Invoices/")[-1]
        got = {"status": demo.status(row) if row else "never arrived", "folder": path.split("/")[0] or "none",
               **summarise(logs, demo.env["FINANCE_MANAGER_UPN"]), **look_up_bill(demo, case)}
        results.append((case, compare(case, got), timings(logs, arrived(row)) if row else (None, None)))
    for case, checks, times in results:
        wrong = [f"{name}: expected {want}, got {is_}" for name, want, is_, ok in checks if not ok]
        print(f"{'FAIL' if wrong else 'PASS'}  {case['case']}  {times}  {'; '.join(wrong)}")
    if len(cases) == len(every):
        path = demo_env.ROOT / "docs" / f"test-run-{datetime.now(timezone.utc):%Y-%m-%d}.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(report(results, f"{datetime.now(timezone.utc):%Y-%m-%d}", args.note), encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(demo_env.ROOT).as_posix()}")
    return 0 if all(ok for _, checks, _ in results for *_, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
