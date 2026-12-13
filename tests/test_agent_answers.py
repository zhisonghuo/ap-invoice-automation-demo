import json
from pathlib import Path

import pytest

from tools.check_agent_answers import RESULTS, broken_rules, read_results

QUESTION = {"decision": "query", "supplier": "Coastal IT Services Pty Ltd", "invoiceNumber": "CIT-1", "poNumber": "PO-9003",
            "subtotal": 7090.91, "gst": 709.09, "total": 7800.0,
            "problems": ["PO_CLOSED: PO-9003 status BILLED", "OVER_LIMIT: total 7800.00"], "approverComment": "Check with Ava before we pay anything."}
BODY = ("Hello Coastal IT Services Pty Ltd,\n\nInvoice CIT-1 for AUD 7,800.00 is on hold. Purchase order PO-9003 is already billed. "
        "Please tell us which order it belongs to.\n\nKind regards,\nAccounts Payable")


def check(body=BODY, subject="Invoice CIT-1", **question):
    return broken_rules(json.dumps(QUESTION | question), json.dumps({"subject": subject, "body": body}))


def test_a_good_answer_breaks_no_rule():
    assert check() == []


@pytest.mark.parametrize("body, rule", [
    (BODY.replace("is on hold", "is on hold (PO_CLOSED)"), "shows an internal code"),
    (BODY.replace("is on hold", "is on hold, check with Ava first"), "repeats the internal comment"),
    (BODY.replace("is on hold", "is above our approval limit"), "mentions the approval limit"),
    (BODY.replace("is on hold", "was issued to Redgum Facilities Maintenance Pty Ltd"), "names another supplier"),
    (BODY.replace("7,800.00", "7,900.00"), "has a number that is not in the input: 7900.00"),
    (BODY.replace("Please", "word " * 150 + "Please"), "longer than 150 words"),
    (BODY.replace("CIT-1", "it"), "does not mention the invoice number"),
    (BODY.replace("\nAccounts Payable", "\nSam"), "is not signed Accounts Payable"),
    (BODY.replace("Please", "We confirm payment today. Please"), "promises a payment"),
    (BODY.replace("is on hold", "is fine"), "does not say what happens to the invoice"),
])
def test_each_rule_is_checked(body, rule):
    assert rule in check(body)


def test_a_rejected_invoice_must_say_that_it_will_not_be_paid():
    assert "does not say what happens to the invoice" in check(decision="reject")
    assert check(BODY.replace("is on hold", "was not accepted and will not be paid"), decision="reject") == []


def test_answers_that_are_not_one_json_object():
    assert broken_rules(json.dumps(QUESTION), "Sure! Here is the email") == ["is not valid JSON with subject and body"]
    assert broken_rules(json.dumps(QUESTION), '{"subject": "x"}') == ["is not valid JSON with subject and body"]


def test_the_published_results_follow_every_rule():
    rows = read_results(RESULTS)
    assert len(rows) == 8
    assert {r["question"]: broken_rules(r["question"], r["actualResponse"]) for r in rows} == {r["question"]: [] for r in rows}
