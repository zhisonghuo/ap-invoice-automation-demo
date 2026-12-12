"""Flow definitions: structure that the designer would otherwise only report at save or run time."""
import json
import re

import pytest

from flows import common, deploy, intake, posting, validation
from setup import dataverse_setup as ds

FLOWS = {m.NAME: m.build() for m in (intake, validation, posting)}


def walk(actions, scope=()):
    """Yield (name, action, names of siblings) for every action at every level."""
    for name, a in actions.items():
        yield name, a, set(actions)
        yield from walk(a.get("actions", {}))
        yield from walk(a.get("else", {}).get("actions", {}))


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


@pytest.mark.parametrize("child", [validation, posting], ids=lambda m: m.NAME)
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
    order = [m.NAME for m in deploy.FLOWS]
    assert order.index(posting.NAME) < order.index(validation.NAME) < order.index(intake.NAME)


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
