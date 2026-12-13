import pytest

from tools.export_decision_log import readable

ROLES = {"pat@example.com": "AP approver", "boss@example.com": "Finance manager", "inbox@example.com": "the supplier"}


def entry(step, actor, comment="", changes="", codes="", outcome="OK"):
    return {"step": step, "outcome": outcome, "at": "2026-12-13T01:42:46Z", "actor": actor, "comment": comment, "changes": changes, "codes": codes}


def test_people_become_roles():
    got = readable("T4", entry("Approved", "Pat Lee (pat@example.com)", "Agreed for December."), ROLES)
    assert got["decided_by"] == "AP approver" and got["comment"] == "Agreed for December."
    assert "Pat" not in str(got) and "@" not in str(got)


def test_the_sender_of_an_invoice_is_the_supplier():
    assert readable("T1", entry("Extracted", "who@example.com", "T1.pdf"), ROLES)["decided_by"] == "Supplier (by email)"


def test_addresses_in_a_comment_become_roles():
    assert readable("T7", entry("Approval requested", "Automatic", "Card sent to Boss@example.com"), ROLES)["comment"] == "Card sent to Finance manager"
    assert readable("T5", entry("Email sent", "Pat Lee (pat@example.com)", "To inbox@example.com: GST"), ROLES)["comment"] == "To the supplier: GST"


def test_changes_are_readable():
    got = readable("T8", entry("Corrected", "Pat Lee (pat@example.com)", changes='[{"field":"invoiceDate","before":"2026-12-06","after":"2026-12-08"}]'), ROLES)
    assert got["changed_values"] == "invoiceDate: 2026-12-06 -> 2026-12-08"


@pytest.mark.parametrize("actor,comment", [("Someone New (new@example.com)", ""), ("Automatic", "Card sent to new@example.com")])
def test_an_unknown_address_stops_the_export(actor, comment):
    with pytest.raises(SystemExit):
        readable("T4", entry("Approved", actor, comment), ROLES)
