"""Reset and end-to-end runner: the decisions they take, without any network."""
from datetime import datetime, timedelta, timezone

import pytest

from tools import demo_env, reset_demo, run_test_set as run

CASES = demo_env.expected_cases()
T1, T5, T7, T8 = (next(c for c in CASES if c["case"] == n) for n in ("T1", "T5", "T7", "T8"))


def bill(number="INV-1001", contact="Harbourline Office Supplies Pty Ltd", status="AUTHORISED", total=727.10, type_="ACCPAY"):
    return {"InvoiceNumber": number, "Contact": {"Name": contact}, "Status": status, "Type": type_, "Total": total, "InvoiceID": f"id-{number}-{status}"}


def test_only_files_of_the_test_set_are_recognised():
    assert [demo_env.case_of_file(n) for n in ("031514-T1.pdf", "081910-T4 1.pdf", "T5.pdf")] == ["T1", "T4", None]
    assert [demo_env.case_of_file(n) for n in ("031514-T9.pdf", "031514-T10.pdf", "031514-Statement.pdf", "")] == [None] * 4


def test_reset_voids_only_open_bills_of_the_test_set():
    change, paid = reset_demo.bills_to_remove([
        bill(), bill(status="DRAFT"), bill(status="VOIDED"), bill(status="PAID"), bill(type_="ACCREC"),
        bill(contact="Somebody Else"), bill("INV-5555")], CASES)
    assert [(b["InvoiceID"], s) for b, s in change] == [("id-INV-1001-AUTHORISED", "VOIDED"), ("id-INV-1001-DRAFT", "DELETED")]
    assert [b["InvoiceID"] for b in paid] == ["id-INV-1001-PAID"]


def test_reset_reopens_only_the_demo_purchase_orders():
    pos = [{"PurchaseOrderNumber": n, "Status": s} for n, s in (("PO-9001", "BILLED"), ("PO-9002", "AUTHORISED"), ("PO-0001", "BILLED"), ("PO-9003", "DELETED"))]
    reopen, broken = reset_demo.pos_to_reopen(pos, {"PO-9001", "PO-9002", "PO-9003"})
    assert [p["PurchaseOrderNumber"] for p in reopen] == ["PO-9001"]
    assert [p["PurchaseOrderNumber"] for p in broken] == ["PO-9003"]  # a deleted PO cannot be opened again


def test_reset_takes_rows_of_the_test_set_and_names_the_others():
    rows = [{"zhisong_pdfurl": "https://x/Invoices/Posted/031514-T1.pdf"}, {"zhisong_pdfurl": None}, {"zhisong_pdfurl": "https://x/Invoices/Inbox/a/101010-Real.pdf"}]
    mine, others = reset_demo.split_rows(rows)
    assert mine == rows[:1] and others == rows[1:]


def test_reset_waits_until_xero_has_forgotten_the_idempotency_keys():
    """Seen live: a key was still answered with the old (by then voided) bill 8 min 15 s after its first use, not 6 min as documented."""
    now = datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc)
    ago = lambda step, minutes: {"step": step, "at": now - timedelta(minutes=minutes)}  # noqa: E731
    assert reset_demo.seconds_to_wait([], now) == 0
    assert reset_demo.seconds_to_wait([ago("Posted", 50), ago("Posted", 9)], now) == 11 * 60
    assert reset_demo.seconds_to_wait([ago("Write-back failed", 5)], now) == 15 * 60  # the key may have been used here too
    assert reset_demo.seconds_to_wait([ago("Posted", 21), ago("Rejected", 1)], now) == 0


def seen(**kw):
    return {"status": "Posted", "route": "post", "codes": [], "asked": None, "folder": "Posted", "bills": [727.10], "po": "BILLED",
            "attachment": True, "emailed": False, "corrected": False} | kw


def failed(case, observed):
    return [name for name, _, _, ok in run.compare(case, observed) if not ok]


def test_a_clean_invoice_passes():
    assert failed(T1, seen()) == []


@pytest.mark.parametrize("wrong, check", [
    ({"status": "Validated"}, "final status"), ({"route": "approval"}, "first decision"), ({"codes": ["DUPLICATE"]}, "first decision"),
    ({"bills": []}, "bill in Xero"), ({"bills": [727.10, 727.10]}, "bill in Xero"), ({"bills": [727.11]}, "bill in Xero"),
    ({"po": "AUTHORISED"}, "purchase order"), ({"attachment": False}, "PDF on the bill"), ({"folder": "Parked"}, "PDF folder"),
    ({"asked": "AP approver"}, "who was asked"), ({"emailed": True}, "email to the supplier")])
def test_each_difference_is_found(wrong, check):
    assert failed(T1, seen(**wrong)) == [check]


def test_a_query_has_no_bill_and_an_email():
    ok = seen(status="Query sent", route="approval", codes=["GST_MISMATCH"], asked="AP approver", folder="Inbox", bills=[], po="AUTHORISED", attachment=False, emailed=True)
    assert failed(T5, ok) == []
    assert failed(T5, ok | {"bills": [977.5]}) == ["bill in Xero"]
    assert failed(T5, ok | {"emailed": False}) == ["email to the supplier"]


def test_a_large_invoice_goes_to_the_finance_manager():
    ok = seen(route="approval", codes=["OVER_LIMIT"], asked="finance manager", bills=[7800.0])
    assert failed(T7, ok) == []
    assert failed(T7, ok | {"asked": "AP approver"}) == ["who was asked"]


def test_the_poor_scan_must_be_corrected_by_a_person():
    ok = seen(route="approval", codes=["LOW_CONFIDENCE"], asked="AP approver", bills=[565.62], corrected=True)
    assert failed(T8, ok) == []
    assert failed(T8, ok | {"corrected": False}) == ["value corrected"]


def log(step, at, name="", codes="", comment=""):
    return {"step": step, "at": datetime(2026, 12, 13, 1, 0, at, tzinfo=timezone.utc), "name": name, "codes": codes, "comment": comment}


def test_the_first_check_counts_not_the_one_after_a_correction():
    logs = [log("Validated", 1, "Validated - Failed"), log("Validated", 2, "Validated - approval", "LOW_CONFIDENCE"),
            log("Approval requested", 3, comment="Card sent to boss@example.com"), log("Corrected", 4), log("Validated", 5, "Validated - post")]
    assert run.summarise(logs, "boss@example.com") == {
        "route": "approval", "codes": ["LOW_CONFIDENCE"], "asked": "finance manager", "emailed": False, "corrected": True}
    assert run.summarise(logs, "other@example.com")["asked"] == "AP approver"


def test_timing_leaves_out_the_time_people_needed():
    logs = [log("Validated", 20, "Validated - approval"), log("Approved", 40), log("Posted", 55)]
    sent = datetime(2026, 12, 13, 1, 0, 0, tzinfo=timezone.utc)
    assert run.timings(logs, sent) == (20, 15)
    assert run.timings([log("Validated", 20, "Validated - post"), log("Posted", 31)], sent) == (20, 11)
    assert run.timings([log("Validated", 20, "Validated - auto_reject")], sent) == (20, None)


def test_a_case_is_finished_only_when_its_email_was_sent():
    t6 = next(c for c in CASES if c["case"] == "T6")
    assert not run.finished(t6, "Rejected", [log("Rejected", 1)])
    assert run.finished(t6, "Rejected", [log("Rejected", 1), log("Email sent", 2)])
    assert run.finished(T1, "Posted", []) and run.finished(T1, "Write-back failed", [])
    assert not run.finished(T1, "Validated", [])


def test_report_has_no_addresses_and_counts_the_passes():
    text = run.report([(T1, run.compare(T1, seen()), (20, 11)), (T5, run.compare(T5, seen()), (21, None))], "2026-12-13", "A note.")
    assert "1 of 2 cases pass" in text and "A note." in text and "@" not in text
    assert "| T1 | " in text and "FAIL" in text


def test_the_copy_arrives_when_its_purchase_order_is_already_billed():
    """expected.csv describes T3 on its own. Live it follows T1, which has closed PO-9001 by then."""
    t3 = next(c for c in CASES if c["case"] == "T3")
    ok = seen(status="Rejected", route="auto_reject", codes=["DUPLICATE", "PO_CLOSED"], folder="Rejected", bills=[])
    assert failed(t3, ok) == []
    assert failed(t3, ok | {"codes": ["PO_CLOSED"]}) == ["first decision"]
    assert failed(t3, ok | {"codes": ["DUPLICATE"]}) == ["first decision"]


def test_arrival_time_comes_from_the_stored_file_name():
    row = {"zhisong_pdfurl": "https://x/Invoices/Posted/235958-T1.pdf", "createdon": "2026-12-14T00:00:40Z"}
    assert run.arrived(row) == datetime(2026, 12, 13, 23, 59, 58, tzinfo=timezone.utc)  # just before midnight
    assert run.arrived(row | {"createdon": "2026-12-13T23:59:59Z"}) == datetime(2026, 12, 13, 23, 59, 58, tzinfo=timezone.utc)


def test_the_result_is_read_after_the_last_step_not_when_the_status_changes(monkeypatch, capsys):
    """The flow saves the status first and moves the PDF after that: a case seen in between is not a failure."""
    from setup import dataverse_setup as ds
    status = ds.OPTION_PREFIX * 10_000 + ds.INVOICE_STATUS.index("Rejected")
    folders = iter([None, None, "Inbox/2026-12-13", "Rejected"])  # still in the system? / after sending / status saved / PDF moved

    class FakeDemo:
        env = {"FINANCE_MANAGER_UPN": "boss@example.com"}
        status = staticmethod(demo_env.Demo.status)
        send_invoice = staticmethod(lambda case, pdf: None)
        bills = staticmethod(lambda numbers: [])

        def rows(self):
            folder = next(folders)
            return [] if folder is None else [{"zhisong_invoiceid": "1", "zhisong_status": status, "createdon": "2026-12-13T01:01:00Z",
                                               "zhisong_pdfurl": f"https://example.com/Invoices/{folder}/010000-T3.pdf"}]

        def logs(self, _):
            return [log("Validated", 20, "Validated - auto_reject", "DUPLICATE, PO_CLOSED")]

    monkeypatch.setattr(run.demo_env, "Demo", FakeDemo)
    monkeypatch.setattr(run, "look_up_bill", lambda demo, case: {"bills": [], "attachment": False, "po": "BILLED"})
    monkeypatch.setattr(run.time, "sleep", lambda s: None)
    assert run.main(["--cases", "T3"]) == 0, capsys.readouterr().out
