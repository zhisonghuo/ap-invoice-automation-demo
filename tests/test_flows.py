"""Flow definitions: structure that the designer would otherwise only report at save or run time."""
import json
import re

import pytest

from flows import approval, common, deploy, intake, posting, query, recheck, validation
from setup import dataverse_setup as ds

FLOWS = {m.NAME: m.build() for m in (intake, validation, approval, posting, recheck, query)}


def walk(actions, scope=()):
    """Yield (name, action, names of siblings) for every action at every level."""
    for name, a in actions.items():
        yield name, a, set(actions)
        yield from walk(a.get("actions", {}))
        yield from walk(a.get("else", {}).get("actions", {}))
        for case in [*a.get("cases", {}).values(), a.get("default", {})]:
            yield from walk(case.get("actions", {}))


@pytest.fixture(params=FLOWS, ids=lambda n: n)
def definition(request):
    return FLOWS[request.param]["properties"]["definition"]


def test_action_names_are_unique_and_run_after_exists(definition):
    names = []
    for name, a, siblings in walk(definition["actions"]):
        names.append(name)
        assert set(a.get("runAfter", {})) <= siblings, name
    assert len(names) == len(set(names))


def test_every_referenced_action_exists(definition):
    names = {n for n, _, _ in walk(definition["actions"])}
    used = set(re.findall(r"(?:outputs|body|items)\('([^']+)'\)", json.dumps(definition)))
    assert used <= names


def test_every_parameter_is_an_environment_variable_of_the_solution(definition):
    declared = set(definition["parameters"])
    used = set(re.findall(r"parameters\('([^']+)'\)", json.dumps(definition)))
    assert used <= declared
    schema = {v.schema_name for v in ds.ENV_VARS}
    assert {p["metadata"]["schemaName"] for n, p in definition["parameters"].items() if not n.startswith("$")} <= schema


def test_columns_written_exist(definition):
    tables = {"zhisong_invoices": ds.INVOICE_COLUMNS, "zhisong_invoicedecisionlogs": ds.DECISION_LOG_COLUMNS}
    for name, a, _ in walk(definition["actions"]):
        p = a.get("inputs", {}).get("parameters", {}) if isinstance(a.get("inputs"), dict) else {}
        if p.get("entityName") in tables:
            cols = {c.logical_name for c in tables[p["entityName"]]} | {"zhisong_name", "zhisong_Invoice@odata.bind"}
            assert {k[5:] for k in p if k.startswith("item/")} <= cols, name


def test_http_calls_hide_their_inputs_and_keys_are_parameters(definition):
    for name, a, _ in walk(definition["actions"]):
        if a["type"] == "Http":
            assert a["runtimeConfiguration"]["secureData"]["properties"] == ["inputs"], name
            keys = [v for k, v in a["inputs"]["headers"].items() if k in ("Ocp-Apim-Subscription-Key", "x-functions-key")]
            assert len(keys) == 1 and keys[0].startswith("@parameters("), name


def test_only_connection_references_are_used():
    for flow in FLOWS.values():
        for api, ref in flow["properties"]["connectionReferences"].items():
            assert ref["connection"] == {"connectionReferenceLogicalName": common.CONNECTORS[api][0]}


def test_intake_maps_every_contract_field():
    actions = {n: a for n, a, _ in walk(FLOWS[intake.NAME]["properties"]["definition"]["actions"])}
    invoice = actions["Invoice"]["inputs"]
    assert set(invoice) == {"supplierName", "supplierTaxNumber", "invoiceNumber", "invoiceDate", "poNumber", "currency",
                            "subtotal", "gst", "total", "lines", "fieldConfidence", "dueDate"}
    assert set(actions["Invoice_lines"]["inputs"]["select"]) == {"description", "itemCode", "quantity", "unitPrice", "amount"}
    from ap_rules.rules import KEY_FIELDS
    assert set(KEY_FIELDS) <= set(invoice["fieldConfidence"])


def test_choice_values():
    assert (common.status("Received"), common.status("Query sent")) == (999990000, 999990007)
    assert common.step("Duplicate rejected") == 999990011


def test_waits_are_at_least_5_seconds(definition):
    """Power Automate rejects shorter waits at run time, not when the flow is saved."""
    for name, a, _ in walk(definition["actions"]):
        if a["type"] == "Wait" and a["inputs"]["interval"]["unit"] == "Second":
            assert a["inputs"]["interval"]["count"] >= 5, name


def actions_of(module):
    return {n: a for n, a, _ in walk(FLOWS[module.NAME]["properties"]["definition"]["actions"])}


@pytest.mark.parametrize("child", [validation, approval, posting, query], ids=lambda m: m.NAME)
def test_child_flows_use_embedded_connections_and_answer_first(child):
    """A caller gives up after 120 seconds, so the child answers before the slow work starts."""
    flow = FLOWS[child.NAME]["properties"]
    assert flow["definition"]["triggers"]["manual"]["kind"] == "Button"
    assert all(r["runtimeSource"] == "embedded" for r in flow["connectionReferences"].values())
    assert flow["definition"]["actions"]["Respond"]["runAfter"] == {}


def test_intake_calls_validation_for_new_and_waiting_rows():
    a = actions_of(intake)
    assert a["Validate_invoice"]["inputs"]["host"]["workflowReferenceName"] == validation.FLOW_ID
    assert str(common.status("Received")) in a["Row_to_validate"]["inputs"]


def test_rules_request_matches_the_contract():
    from ap_rules.rules import DEFAULTS
    a = actions_of(validation)
    body = a["Ask_the_rules_engine"]["inputs"]["body"]
    assert set(body) == {"invoice", "po", "itemPrices", "priorInvoices", "settings"}
    assert set(body["settings"]) == set(DEFAULTS)
    assert set(a["PO_lines"]["inputs"]["select"]) == {"itemCode", "description", "quantity", "unitPrice"}
    prior = {"supplierTaxNumber", "invoiceNumber", "total", "invoiceDate", "status"}
    assert set(a["Earlier_in_Dataverse"]["inputs"]["select"]) == prior
    assert set(a["Earlier_in_Xero"]["inputs"]["select"]) == prior


def test_only_a_404_means_the_po_does_not_exist():
    """Any other Xero error must fail the step, not turn into PO_NOT_FOUND."""
    po = actions_of(validation)["PO"]
    assert po["runAfter"] == {"Has_PO_number": ["Succeeded", "Failed"]}
    assert "404" in po["inputs"] and "['body']['PurchaseOrders'][0]" in po["inputs"]


def test_duplicate_check_only_looks_at_earlier_invoices():
    f = actions_of(validation)["Earlier_invoices"]["inputs"]["parameters"]["$filter"]
    assert "createdon le " in f and "zhisong_invoiceid ne " in f
    assert f"zhisong_status ne {common.status('Rejected')}" in f
    assert f"zhisong_status ne {common.status('Query sent')}" in f  # a corrected invoice keeps its number


def test_of_two_copies_from_the_same_second_only_one_is_the_earlier_one():
    """createdon has no fractions of a second, so the row ID decides between two equal times."""
    a = actions_of(validation)
    assert "createdon" in a["Earlier_invoices"]["inputs"]["parameters"]["$select"].split(",")
    where = a["Earlier_copies"]["inputs"]["where"]
    assert "less(item()?['createdon'], " in where and "less(item()?['zhisong_invoiceid'], " in where
    assert a["Earlier_in_Dataverse"]["inputs"]["from"] == "@body('Earlier_copies')"


def test_an_invoice_is_not_a_duplicate_of_its_own_bill():
    a = actions_of(validation)
    assert "zhisong_xerobillid" in a["Bills_of_other_invoices"]["inputs"]["where"]
    assert a["Earlier_in_Xero"]["inputs"]["from"] == "@body('Bills_of_other_invoices')"


def test_a_pdf_that_cannot_be_read_is_announced():
    a = actions_of(intake)
    tell = a["Tell_the_channel_not_read"]
    assert tell["runAfter"] == {"Log_reading_failed": ["Succeeded", "Failed"]}
    assert common.html("items('For_each_PDF')?['name']") in tell["inputs"]["parameters"]["body/messageBody"]


def test_unreadable_invoices_do_not_share_a_duplicate_key():
    key = actions_of(validation)["Save_decision"]["inputs"]["parameters"]["item/zhisong_idempotencykey"]
    assert "empty(" in key and "zhisong_invoiceid" in key


def test_teams_messages_escape_supplier_text():
    assert common.html("x") == "replace(replace(string(coalesce(x, '')), '&', '&amp;'), '<', '&lt;')"


def test_po_numbers_xero_cannot_look_up_go_to_approval():
    """Xero answers 500, not 404, when the number in the URL has one of these (tested live 2026-12-12)."""
    a = actions_of(validation)
    for char in "?%*<>":
        assert f"contains(coalesce(outputs('Invoice_data')?['poNumber'], ''), '{char}')" in a["PO_number_to_look_up"]["inputs"]
    assert a["Get_PO"]["inputs"]["parameters"]["PurchaseOrder"] == "@outputs('PO_number_to_look_up')"
    assert a["PO"]["inputs"].startswith("@if(empty(outputs('PO_number_to_look_up')), null, ")


def test_child_flows_are_deployed_before_their_callers():
    """Also proves that no two flows call each other: those could not be installed in a new environment."""
    ids = {m.FLOW_ID for m in deploy.FLOWS if hasattr(m, "FLOW_ID")}
    done = set()
    for m in deploy.FLOWS:
        called = {a["inputs"]["host"]["workflowReferenceName"] for a in actions_of(m).values() if a["type"] == "Workflow"}
        assert called <= ids and called <= done, m.NAME
        done.add(getattr(m, "FLOW_ID", None))
    assert {m.NAME for m in deploy.FLOWS} == set(FLOWS)


def test_validation_posts_only_the_post_route():
    a = actions_of(validation)
    assert a["Post_to_Xero"]["inputs"]["host"]["workflowReferenceName"] == posting.FLOW_ID
    assert a["Is_it_ready_to_post"]["expression"] == {"equals": ["@body('Ask_the_rules_engine')?['route']", "post"]}


def test_only_cleared_invoices_are_posted():
    """Approved, or a retry, or Validated with nobody needed (level 0). Posted and Rejected never match."""
    allowed = json.dumps(actions_of(posting)["Only_if_cleared"]["expression"])
    for name in ("Approved", "Write-back failed", "Validated"):
        assert str(common.status(name)) in allowed
    for name in ("Received", "Awaiting approval", "Rejected", "Posted", "Query sent"):
        assert str(common.status(name)) not in allowed
    assert "approverlevel" in allowed


def test_bill_is_looked_up_before_it_is_created():
    """Xero forgets an idempotency key after 6 minutes, so the key alone does not stop a second bill."""
    a = actions_of(posting)
    assert a["Find_existing_bill"]["inputs"]["parameters"]["InvoiceNumbers"] == "@outputs('Invoice_data')?['invoiceNumber']"
    assert "VOIDED" not in a["Find_existing_bill"]["inputs"]["parameters"]["Statuses"]
    assert "Create_bill" in a["Create_the_bill_if_missing"]["actions"]
    assert a["Create_bill"]["inputs"]["parameters"]["Idempotency-Key"] == "@outputs('Invoice_row')?['body']?['zhisong_idempotencykey']"
    assert a["Create_bill"]["inputs"]["retryPolicy"] == common.RETRY


def test_bill_body():
    p = actions_of(posting)["Create_bill"]["inputs"]["parameters"]
    bill = p["body/Invoices"][0]
    assert (bill["Type"], bill["Status"], bill["LineAmountTypes"]) == ("ACCPAY", "AUTHORISED", "Exclusive")
    assert set(bill) == {"Type", "Status", "LineAmountTypes", "Contact", "InvoiceNumber", "Reference", "Date", "DueDate", "LineItems"}
    assert set(actions_of(posting)["Bill_lines"]["inputs"]["select"]) == {
        "ItemCode", "Description", "Quantity", "UnitAmount", "LineAmount", "AccountCode", "TaxType"}


def test_checks_before_posting():
    problem = actions_of(posting)["Problem"]["inputs"]
    for check in ("No purchase order", "another supplier", "The purchase order is", "no date", "lines do not add up", "GST", "total"):
        assert check in problem


def test_a_failed_post_is_parked_and_announced():
    a = actions_of(posting)
    parked = a["Was_it_posted"]["else"]["actions"]
    assert parked["Save_parked"]["inputs"]["parameters"]["item/zhisong_status"] == common.status("Write-back failed")
    assert {"Move_PDF_to_Parked", "Log_write_back_failed", "Tell_the_channel"} <= set(parked)
    # Moving the file may fail; the status, log and alert must still happen.
    assert set(parked["Save_parked"]["runAfter"]["Move_PDF_to_Parked"]) == {"Succeeded", "Failed", "Skipped", "TimedOut"}


def test_empty_numbers_never_reach_a_xero_search_result():
    """An empty invoice number makes Xero return every bill of the supplier, so it must stop the post first."""
    problem = actions_of(posting)["Problem"]["inputs"]
    assert problem.startswith("@if(or(empty(outputs('Invoice_data')?['poNumber']), ")
    assert problem.index("empty(outputs('Invoice_data')?['invoiceNumber'])") < problem.index("The purchase order is ")


def test_parking_reasons_are_clear():
    a = actions_of(posting)
    assert "404), 'There is no purchase order with this number in Xero.'" in a["Reason"]["inputs"]
    assert "'0.00')" in a["Log_posted"]["inputs"]["parameters"]["item/zhisong_comment"]


def test_filing_the_pdf_does_not_decide_whether_it_is_posted():
    """Bill, attachment and PO must succeed. Moving the PDF may fail (it may already be in the folder)."""
    save = actions_of(posting)["Save_posted"]["runAfter"]
    assert save["Close_the_PO_if_open"] == ["Succeeded"]
    assert set(save["Move_PDF_to_Posted"]) == {"Succeeded", "Failed", "Skipped", "TimedOut"}


# --- approval flow -------------------------------------------------------------------------------

def test_validation_sends_the_approval_route_to_a_person():
    a = actions_of(validation)
    assert a["Does_a_person_decide"]["expression"] == {"equals": ["@body('Ask_the_rules_engine')?['route']", "approval"]}
    assert a["Ask_for_approval"]["inputs"]["host"]["workflowReferenceName"] == approval.FLOW_ID


def test_approval_starts_once_and_only_for_the_approval_route():
    """A second call finds status Awaiting approval and does nothing."""
    e = json.dumps(actions_of(approval)["Only_if_a_person_must_decide"]["expression"])
    assert str(common.status("Validated")) in e and "zhisong_approverlevel" in e
    assert str(common.status("Awaiting approval")) not in e


def test_high_totals_and_escalations_go_to_the_finance_manager():
    to = actions_of(approval)["Recipient"]["inputs"]
    assert to == ("@if(or(equals(variables('Stage'), 3), equals(outputs('Invoice_row')?['body']?['zhisong_approverlevel'], 2)), "
                  f"{common.env('FinanceManagerEmail')}, {common.env('ApApproverEmail')})")


def test_reminder_and_escalation_times_come_from_settings():
    a = actions_of(approval)
    limits = [a[f"Ask_{n}"]["limit"]["timeout"] for n in (1, 2, 3)]
    assert common.env("ReminderHours") in limits[0] and common.env("EscalationHours") in limits[1] and limits[2] == "P20D"
    assert all(common.env("DemoMode") in limit for limit in limits[:2])
    assert a["No_answer_1"]["runAfter"] == {"Ask_1": ["TimedOut"]} and a["No_answer_1"]["inputs"] == {"name": "Stage", "value": 2}
    assert a["Until_answered"]["limit"]["count"] == 3


def test_time_limits_only_use_settings(definition):
    """Power Automate rejects a limit that reads the output of an earlier step."""
    for name, a, _ in walk(definition["actions"]):
        assert not re.search(r"(outputs|body|variables)\(", json.dumps(a.get("limit", {}))), name


def test_a_card_that_cannot_be_delivered_is_announced():
    a = actions_of(approval)
    for n in (1, 2, 3):
        assert a[f"Not_delivered_{n}"]["runAfter"] == {f"Ask_{n}": ["Failed"]}
    assert "Tell_the_channel_nobody_answered" in a


def test_approval_card_is_a_valid_adaptive_card():
    card = approval.card()
    assert (card["type"], card["version"]) == ("AdaptiveCard", "1.5")
    text = json.dumps(card)
    assert "{{" not in text  # every placeholder has an expression
    ids = {e["id"] for e in approval.elements(card) if e["type"].startswith("Input.")}
    assert ids == {"poNumber", "invoiceNumber", "supplierTaxNumber", "invoiceDate", "comment"}


def test_approve_is_not_offered_when_xero_could_not_take_the_bill():
    buttons = actions_of(approval)["Buttons"]["inputs"]
    assert buttons.startswith("@if(outputs('Cannot_be_posted'), ")
    _, blocked, normal = buttons.split("), createArray(")
    assert '"recheck"' in blocked and '"approve"' not in blocked
    assert '"approve"' in normal and '"recheck"' not in normal
    for what in ("GST_MISMATCH", "PO_NOT_FOUND", "GST_NO_MISSING", "SUMS_MISMATCH", "?['invoiceNumber']", "?['invoiceDate']"):
        assert what in actions_of(approval)["Cannot_be_posted"]["inputs"]


def test_supplier_text_cannot_put_a_link_on_the_card():
    """Cards read Markdown, so [text](address) in an invoice would become a link next to the buttons."""
    assert common.plain("x") == "replace(replace(string(coalesce(x, '')), '[', '('), ']', ')')"
    a = actions_of(approval)
    for name in ("Reason_lines", "Invoice_rows", "PO_rows"):
        assert "'[', '('" in json.dumps(a[name])


def test_corrected_values_are_checked_again_before_posting():
    a = actions_of(approval)
    again = a["Was_it_corrected"]["actions"]
    save = again["Save_correction"]["inputs"]["parameters"]
    assert save["item/zhisong_status"] == common.status("Received")
    assert {"item/zhisong_extractedjson", "item/zhisong_ponumber", "item/zhisong_invoicenumber",
            "item/zhisong_suppliertaxnumber", "item/zhisong_invoicedate"} <= set(save)
    assert "item/zhisong_changes" in again["Log_corrected"]["inputs"]["parameters"]
    assert again["Save_correction"]["runAfter"] == {"Log_corrected": ["Succeeded"]}  # last: the status starts the new check
    assert "Post_the_approved_invoice" not in again
    trigger = FLOWS[recheck.NAME]["properties"]["definition"]["triggers"]["When_set_back_to_Received"]["inputs"]["parameters"]
    assert trigger["subscriptionRequest/filterexpression"] == f"zhisong_status eq {common.status('Received')}"
    assert actions_of(recheck)["Check_the_invoice_again"]["inputs"]["host"]["workflowReferenceName"] == validation.FLOW_ID


def test_confirmed_fields_match_the_rules_engine():
    from ap_rules.rules import KEY_FIELDS
    assert approval.CONFIRMED == {f: 1 for f in KEY_FIELDS}


def test_approved_is_saved_before_posting():
    a = actions_of(approval)
    assert a["Save_approved"]["inputs"]["parameters"]["item/zhisong_status"] == common.status("Approved")
    assert a["Log_approved"]["runAfter"] == {"Save_approved": ["Succeeded"]}
    assert a["Post_the_approved_invoice"]["runAfter"] == {"Log_approved": ["Succeeded"]}
    assert "responder" in a["Log_approved"]["inputs"]["parameters"]["item/zhisong_actor"]


def test_an_answer_counts_only_while_the_invoice_is_waiting():
    a = actions_of(approval)
    assert str(common.status("Awaiting approval")) in json.dumps(a["Is_it_still_waiting"]["expression"])


def test_new_decision_steps_are_added_at_the_end():
    """The numbers of the existing steps must not change: rows already use them."""
    assert ds.DECISION_STEPS[-3:] == ["Duplicate rejected", "Corrected", "Query requested"]


def test_an_unknown_po_does_not_break_the_card():
    """Xero's 404 has a text body, and reading a property of a text fails (seen live 2026-12-12)."""
    po = actions_of(approval)["PO"]
    assert "statusCode'], 200)" in po["inputs"] and po["runAfter"] == {"Has_PO_number": ["Succeeded", "Failed"]}


def test_waiting_status_is_set_when_the_card_is_ready():
    steps = actions_of(approval)["Prepare_the_card"]["actions"]
    followed = {name for a in steps.values() for name in a["runAfter"]}
    assert set(steps) - followed == {"Save_awaiting_approval"}


def test_supplier_name_comes_from_xero_when_the_abn_is_known():
    """A long name that wraps on the PDF was read as "Ltd" (seen live 2026-12-12); the ABN was right."""
    a = actions_of(validation)
    assert a["Find_supplier"]["inputs"]["parameters"]["where"] == common.supplier_filter()
    save = a["Save_decision"]["inputs"]["parameters"]
    for column in ("item/zhisong_suppliername", "item/zhisong_name"):
        assert "outputs('Find_supplier')?['body']?['Contacts']?[0]?['Name']" in save[column]


def test_supplier_filter_cannot_be_broken_by_invoice_text():
    """The ABN comes from a PDF. A quote in it would end the text in the Xero filter."""
    f = common.supplier_filter()
    assert f.startswith('TaxNumber!=null AND TaxNumber.Replace(" ","")=="@{') and f.endswith('}"')
    assert "'\"', '')" in f


def test_card_shows_the_saved_supplier_name():
    card = json.dumps(actions_of(approval)["Card"]["inputs"])
    assert "['zhisong_suppliername']" in card and "['supplierName']" not in card


def test_an_abn_with_spaces_is_not_a_correction():
    """The card shows the ABN as printed. Sending it back unchanged must not start a new check (seen live 2026-12-12)."""
    values = actions_of(approval)["New_values"]["inputs"]
    read = "outputs('Invoice_data')?['supplierTaxNumber']"
    typed = "replace(trim(coalesce(variables('Answer')?['data']?['supplierTaxNumber'], '')), ' ', '')"
    assert values["supplierTaxNumber"] == f"@if(or(empty({typed}), equals({typed}, replace(string(coalesce({read}, '')), ' ', ''))), {read}, {typed})"


# --- supplier query flow -------------------------------------------------------------------------

def test_reject_and_query_tell_the_supplier():
    a = actions_of(approval)
    for name in ("Tell_the_supplier", "Ask_the_supplier"):
        assert a[name]["inputs"]["host"]["workflowReferenceName"] == query.FLOW_ID
    assert a["Ask_the_supplier"]["runAfter"] == {"Log_query_requested": ["Succeeded"]}


def test_nothing_is_sent_without_a_person():
    a = actions_of(query)
    assert a["Send_or_not"]["expression"] == {"equals": ["@outputs('Check_the_email')?['body']?['data']?['decision']", "send"]}
    assert set(a["Send_or_not"]["actions"]) >= {"Send_the_email", "Log_sent"}
    assert sum(x["type"] == "OpenApiConnection" and x["inputs"]["host"]["operationId"].startswith("SharedMailboxSendEmail")
               for m in (intake, validation, approval, posting, recheck, query) for x in actions_of(m).values()) == 1


def test_supplier_address_comes_from_xero():
    """Never from the invoice: a false invoice would carry a false address."""
    to = next(e for e in approval.elements(query.card()) if e.get("id") == "to")
    assert to["value"] == "@coalesce(outputs('Find_supplier')?['body']?['Contacts']?[0]?['EmailAddress'], '')"
    # If Xero does not answer, the officer still gets the card and types the address.
    assert actions_of(query)["Message"]["runAfter"] == {"Find_supplier": ["Succeeded", "Failed"]}


def test_a_missing_or_broken_draft_still_reaches_the_officer():
    a = actions_of(query)
    assert set(a["Draft"]["runAfter"]["Read_the_answer"]) == {"Succeeded", "Failed", "Skipped", "TimedOut"}
    assert "fromAgent" in a["Draft"]["inputs"]


def test_agent_message_matches_the_instructions():
    from setup import agent_setup
    text = agent_setup.INSTRUCTIONS.read_text(encoding="utf-8")
    for field in query.message():
        assert field in text, field
    assert "{" not in text  # Copilot Studio reads braces in instructions as variables


def test_the_agent_knows_every_reason_code():
    from setup import agent_setup
    import ap_rules.rules as rules, inspect
    codes = set(re.findall(r'reason\("([A-Z_]+)"', inspect.getsource(rules))) - {"DUPLICATE"}  # duplicates are rejected without an email
    text = agent_setup.INSTRUCTIONS.read_text(encoding="utf-8")
    assert len(codes) == 12 and all(f"- {code}:" in text for code in codes)


def test_email_text_is_escaped_and_keeps_its_lines():
    body = actions_of(query)["Send_the_email"]["inputs"]["parameters"]["emailMessage/Body"]
    assert "'&lt;'" in body and "'<br>'" in body


def test_an_unsent_query_goes_back_to_the_approver():
    a = actions_of(query)
    assert a["Back_to_the_approver"]["inputs"]["parameters"]["item/zhisong_status"] == common.status("Received")
    assert a["Save_query_sent"]["inputs"]["parameters"]["item/zhisong_status"] == common.status("Query sent")


def test_discard_works_with_empty_boxes():
    discard = next(x for x in query.card()["actions"] if x["title"] == "Discard")
    assert discard["associatedInputs"] == "none"


def test_agent_evaluation_cases():
    """Copilot Studio accepts 1,000 characters per question. The cases must look like the flow's real messages."""
    import csv
    from pathlib import Path
    rows = list(csv.DictReader((Path(__file__).parent.parent / "test-set" / "agent_eval.csv").open(encoding="utf-8")))
    assert len(rows) == 8 and list(rows[0]) == ["Question", "Expected response"]
    seen = set()
    for r in rows:
        assert len(r["Question"]) <= 1000
        message = json.loads(r["Question"])
        assert set(message) == set(query.message())
        seen |= {p.split(":")[0] for p in message["problems"]}
    assert len(seen) == 9


def test_a_corrected_abn_is_saved_as_digits_like_intake_does():
    """Posting compares the saved number with Xero. With spaces it looked like another supplier's."""
    saved = actions_of(approval)["Save_correction"]["inputs"]["parameters"]["item/zhisong_suppliertaxnumber"]
    assert saved == f"@{common.digits("outputs('New_values')?['supplierTaxNumber']")}"
