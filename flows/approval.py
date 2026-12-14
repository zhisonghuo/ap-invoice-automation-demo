"""AP - Exception approval (child flow): a Teams card for the approver, a reminder, an escalation, then the decision.

Approve       -> post to Xero
Correct       -> save the new values and check the invoice again (nothing corrected by hand skips the rules)
Reject, Query -> record the decision; AP - Supplier query writes to the supplier
"""
from __future__ import annotations

import json
from pathlib import Path

from flows import posting, query
from flows.common import (DATAVERSE, ROW, ROW_ID, SHAREPOINT, TEAMS, XERO, after, ask_in_teams, channel_message, child_trigger,
                          clientdata, connector, digits, env, fill, invoice_name, invoice_row, item, log_row, move_pdf, moved_pdf_url,
                          plain, po_number_to_look_up, respond, run_child, status, step, update_row, xero)

NAME = "AP - Exception approval"
DESCRIPTION = "Asks the approver in Teams, sends a reminder, escalates to the finance manager and carries out the decision."
FLOW_ID = "6f0c2c1e-5a0b-4c57-9d3e-2b1a7e9c1103"
CARD_FILE = Path(__file__).resolve().parent.parent / "solution-assets" / "cards" / "approval.json"

INV = "outputs('Invoice_data')"
PO = "outputs('PO')"
ANSWER = "variables('Answer')"
DATA = f"{ANSWER}?['data']"
STAGE = "variables('Stage')"  # 1 = first card, 2 = reminder, 3 = escalation
LEVEL_2 = f"equals({ROW}?['zhisong_approverlevel'], 2)"
MAX_LINES = 15  # Teams refuses cards above about 28 KB
CANNOT_BE_POSTED = ("GST_MISMATCH", "PO_NOT_FOUND", "GST_NO_MISSING", "SUMS_MISMATCH")  # the posting flow would park these
EDITABLE = ("poNumber", "invoiceNumber", "supplierTaxNumber", "invoiceDate")
# The rules engine's key fields: once a person compared them with the PDF, they count as read with certainty.
CONFIRMED = {f: 1 for f in ("supplierTaxNumber", "invoiceNumber", "invoiceDate", "poNumber", "total", "gst")}
ANY = ("Succeeded", "Failed", "Skipped", "TimedOut")


def elements(node):
    """Every element of a card, at any depth."""
    if isinstance(node, dict):
        if "type" in node:
            yield node
        for v in node.values():
            yield from elements(v)
    elif isinstance(node, list):
        for v in node:
            yield from elements(v)


def money(expression: str) -> str:
    return f"if(equals({expression}, null), 'not read', formatNumber({expression}, 'N2'))"


def or_not_read(expression: str) -> str:
    return f"if(empty({expression}), 'not read', {plain(expression)})"


def row(*cells: str) -> dict:
    return {"type": "TableRow", "cells": [{"type": "TableCell", "items": [{
        "type": "TextBlock", "text": text, "wrap": True, "horizontalAlignment": "Left" if i == 0 else "Right"}]}
        for i, text in enumerate(cells)]}


def with_header(rows: str) -> str:
    header = json.dumps(row("Item", "Qty", "Unit price", "Amount"))
    text = f"string(body('{rows}'))"
    return f"json(concat('[{header}', if(empty(body('{rows}')), '', ','), substring({text}, 1, sub(length({text}), 1))))"


def item_text(code: str, description: str) -> str:
    return plain(f"if(empty(item()?['{code}']), item()?['{description}'], concat(item()?['{code}'], ' · ', item()?['{description}']))")


def card() -> dict:
    blocked = "outputs('Cannot_be_posted')"
    po_state = (f"if(empty({PO}), if(empty(outputs('PO_number_to_look_up')), '', "
                "if(equals(outputs('Get_PO')?['statusCode'], 404), ' (not found in Xero)', ' (Xero did not answer)')), "
                f"concat(' (', {PO}?['Status'], ', ', formatNumber({PO}?['SubTotal'], 'N2'), ' before GST)'))")
    values = {
        "heading": f"if(equals({STAGE}, 1), 'An invoice needs your decision', if(or(equals({STAGE}, 2), {LEVEL_2}), "
                   "'Reminder: an invoice is waiting for your decision', 'Escalated: an invoice is waiting for a decision'))",
        "hasStageNote": f"greater({STAGE}, 1)",
        "stageNote": f"if(and(equals({STAGE}, 3), not({LEVEL_2})), 'The AP approver did not answer in time, so this came to you.', "
                     "'This card replaces the earlier one, which no longer works.')",
        "supplier": plain(f"{ROW}?['zhisong_suppliername']"),
        "invoiceNumber": or_not_read(f"{INV}?['invoiceNumber']"),
        "currency": plain(f"{INV}?['currency']"),
        "reasons": "join(body('Reason_lines'), decodeUriComponent('%0A'))",
        "isBlocked": blocked,
        "blockedNote": "'Approve is not offered because this bill could not be posted to Xero as it is. "
                       "Correct a value if it was read wrongly, or ask the supplier.'",
        "invoiceDateShown": or_not_read(f"{INV}?['invoiceDate']"),
        "dueDate": f"if(empty({INV}?['dueDate']), 'not on the invoice', {plain(f"{INV}?['dueDate']")})",
        "abnShown": or_not_read(f"{INV}?['supplierTaxNumber']"),
        "poShown": f"concat({or_not_read(f"{INV}?['poNumber']")}, {po_state})",
        "subtotal": money(f"{INV}?['subtotal']"), "gst": money(f"{INV}?['gst']"), "total": money(f"{INV}?['total']"),
        "invoiceRows": with_header("Invoice_rows"), "poRows": with_header("PO_rows"),
        "hasPoRows": "not(empty(body('PO_rows')))",
        "hasMoreLines": f"or(greater(length(coalesce({INV}?['lines'], json('[]'))), {MAX_LINES}), "
                        f"greater(length(coalesce({PO}?['LineItems'], json('[]'))), {MAX_LINES}))",
        "showCorrections": f"or({blocked}, contains(string(body('Codes')), 'LOW_CONFIDENCE'))",
        "buttons": "outputs('Buttons')",
        **{name: f"string(coalesce({INV}?['{field}'], ''))" for name, field in (
            ("invoiceNumberValue", "invoiceNumber"), ("invoiceDateValue", "invoiceDate"), ("abnValue", "supplierTaxNumber"), ("poValue", "poNumber"))},
    }
    return fill(json.loads(CARD_FILE.read_text(encoding="utf-8")), values)


def button(title: str, decision: str, style: str = "default") -> str:
    return f"json('{json.dumps({"type": "Action.Submit", "title": title, "style": style, "data": {"decision": decision}})}')"


def buttons() -> str:
    open_pdf = json.dumps({"type": "Action.OpenUrl", "title": "Open PDF"})
    others = [button("Query supplier", "query"), button("Reject", "reject", "destructive"),
              f"setProperty(json('{open_pdf}'), 'url', {ROW}?['zhisong_pdfurl'])"]
    blocked = ", ".join([button("Correct and check again", "recheck", "positive"), *others])
    normal = ", ".join([button("Approve", "approve", "positive"), *others])
    return f"@if(outputs('Cannot_be_posted'), createArray({blocked}), createArray({normal}))"


def minutes(setting: str) -> str:
    """A setting in hours as whole minutes. In demo mode the hours are read as minutes."""
    return f"int(first(split(string(mul({env(setting)}, if({env('DemoMode')}, 1, 60))), '.')))"


def prepare_steps() -> dict:
    return {
        "Invoice_data": {"type": "Compose", "runAfter": {}, "inputs": f"@json({ROW}?['zhisong_extractedjson'])"},
        "Last_check": connector(DATAVERSE, "ListRecords", {
            "entityName": "zhisong_invoicedecisionlogs", "$select": "zhisong_payload", "$orderby": "createdon desc", "$top": 1,
            "$filter": f"_zhisong_invoice_value eq @{{{ROW_ID}}} and zhisong_step eq {step('Validated')} and zhisong_payload ne null"},
            after("Invoice_data")),
        "Reasons": {"type": "Compose", "runAfter": after("Last_check"),
                    "inputs": "@json(outputs('Last_check')?['body/value']?[0]?['zhisong_payload'])?['reasons']"},
        "Codes": {"type": "Select", "runAfter": after("Reasons"), "inputs": {"from": "@outputs('Reasons')", "select": item("code")}},
        "Reason_lines": {"type": "Select", "runAfter": after("Codes"), "inputs": {"from": "@outputs('Reasons')", "select":
            f"@concat('- **', item()?['code'], '**: ', {plain("item()?['detail']")}, ' (rule: ', {plain("item()?['rule']")}, ')')"}},
        "Cannot_be_posted": {"type": "Compose", "runAfter": after("Reason_lines"), "inputs":
            f"@or({', '.join(f"contains(string(body('Codes')), '{code}')" for code in CANNOT_BE_POSTED)},"
            f" empty({INV}?['invoiceNumber']), empty({INV}?['invoiceDate']))"},
        # The PO is only shown for comparison: if Xero does not answer, the card still goes out.
        "PO_number_to_look_up": {"type": "Compose", "runAfter": after("Cannot_be_posted"), "inputs": po_number_to_look_up(INV)},
        "Has_PO_number": {"type": "If", "runAfter": after("PO_number_to_look_up"),
            "expression": {"not": {"equals": ["@empty(outputs('PO_number_to_look_up'))", True]}}, "else": {"actions": {}},
            "actions": {"Get_PO": xero("GetPurchaseOrderByNumber", {"PurchaseOrder": "@outputs('PO_number_to_look_up')"})}},
        # Xero answers an unknown number with plain text, so only read the body of a 200.
        "PO": {"type": "Compose", "runAfter": after("Has_PO_number", on=("Succeeded", "Failed")), "inputs":
            "@if(equals(outputs('Get_PO')?['statusCode'], 200), outputs('Get_PO')?['body']?['PurchaseOrders']?[0], null)"},
        "Invoice_rows": {"type": "Select", "runAfter": after("PO"), "inputs": {
            "from": f"@take(coalesce({INV}?['lines'], json('[]')), {MAX_LINES})",
            "select": row(f"@{item_text('itemCode', 'description')}", "@string(coalesce(item()?['quantity'], ''))",
                          f"@{money("item()?['unitPrice']")}", f"@{money("item()?['amount']")}")}},
        "PO_rows": {"type": "Select", "runAfter": after("Invoice_rows"), "inputs": {
            "from": f"@take(coalesce({PO}?['LineItems'], json('[]')), {MAX_LINES})",
            "select": row(f"@{item_text('ItemCode', 'Description')}", "@string(coalesce(item()?['Quantity'], ''))",
                          f"@{money("item()?['UnitAmount']")}", f"@{money("item()?['LineAmount']")}")}},
        "Buttons": {"type": "Compose", "runAfter": after("PO_rows"), "inputs": buttons()},
        # Last: when preparing the card fails, the invoice stays Validated and the flow can be started again.
        "Save_awaiting_approval": update_row({"status": status("Awaiting approval")}, after("Buttons")),
    }


def time_limits() -> list[str]:
    """Time limit of each stage. Power Automate only allows settings here, no values from earlier steps."""
    first = f"max({minutes('ReminderHours')}, 1)"
    second = f"max(sub({minutes('EscalationHours')}, {first}), 1)"
    return [f"@concat('PT', string({first}), 'M')", f"@concat('PT', string({second}), 'M')", "P20D"]  # a run ends after 30 days


def ask_and_wait(stage: int, limit: str) -> dict:
    ask = f"Ask_{stage}"
    thanks = f"Thank you. Your answer for invoice @{{{plain(f"{INV}?['invoiceNumber']")}}} was recorded."
    return {
        ask: ask_in_teams("@outputs('Recipient')", "@string(outputs('Card'))", thanks, {}, limit),
        f"Keep_answer_{stage}": {"type": "SetVariable", "runAfter": after(ask), "inputs": {"name": "Answer", "value": f"@outputs('{ask}')?['body']"}},
        f"No_answer_{stage}": {"type": "SetVariable", "runAfter": after(ask, on=("TimedOut",)), "inputs": {"name": "Stage", "value": stage + 1}},
        f"Not_delivered_{stage}": {"type": "SetVariable", "runAfter": after(ask, on=("Failed",)), "inputs": {"name": "Stage", "value": 99}},
    }


def ask_steps() -> dict:
    """One round of the loop: post a card, wait for the answer or the time limit."""
    is_reminder = f"or(equals({STAGE}, 2), {LEVEL_2})"  # a finance manager's invoice has nobody to escalate to
    names = f"if(equals({STAGE}, 1), 'Approval requested', if({is_reminder}, 'Reminder', 'Escalated'))"
    log = log_row("Approval requested", "Sent", invoice_id=ROW_ID, run_after=after("Card"), actor="Automatic",
                  comment="Card sent to @{outputs('Recipient')}", reasoncodes="@{join(body('Codes'), ', ')}")
    log["inputs"]["parameters"] |= {
        "item/zhisong_name": f"@{{{names}}} - Sent",
        "item/zhisong_step": f"@if(equals({STAGE}, 1), {step('Approval requested')}, if({is_reminder}, {step('Reminder')}, {step('Escalated')}))"}
    return {
        "Recipient": {"type": "Compose", "runAfter": {}, "inputs":
            f"@if(or(equals({STAGE}, 3), {LEVEL_2}), {env('FinanceManagerEmail')}, {env('ApApproverEmail')})"},
        "Card": {"type": "Compose", "runAfter": after("Recipient"), "inputs": card()},
        "Log_asked": log,
        "Ask": {"type": "Switch", "runAfter": after("Log_asked"), "expression": f"@{STAGE}", "default": {"actions": {}},
                "cases": {f"Stage_{n}": {"case": n, "actions": ask_and_wait(n, limit)} for n, limit in enumerate(time_limits(), 1)}},
    }


def new_value(field: str) -> str:
    """What the person typed, or the value read from the PDF when the box was emptied or left as it was."""
    read = f"{INV}?['{field}']"
    typed, shown = f"trim(coalesce({DATA}?['{field}'], ''))", f"string(coalesce({read}, ''))"
    if field == "supplierTaxNumber":  # printed with or without spaces, it is the same number
        typed, shown = f"replace({typed}, ' ', '')", f"replace({shown}, ' ', '')"
    return f"@if(or(empty({typed}), equals({typed}, {shown})), {read}, {typed})"


def decision_steps() -> dict:
    responder = f"{ANSWER}?['responder']"
    said = {"actor": f"@{{{responder}?['displayName']}} (@{{coalesce({responder}?['email'], {responder}?['userPrincipalName'])}})",
            "comment": f"@{{take(coalesce({DATA}?['comment'], ''), 4000)}}", "reasoncodes": "@{join(body('Codes'), ', ')}"}
    corrected = INV
    for field in EDITABLE:
        corrected = f"setProperty({corrected}, '{field}', outputs('New_values')?['{field}'])"
    corrected = f"setProperty({corrected}, 'fieldConfidence', json('{json.dumps(CONFIRMED)}'))"
    correct = {
        # Status Received starts the flow "AP - Check again", so this must be the last step.
        "Save_correction": update_row({
            "status": status("Received"), "extractedjson": f"@{{string({corrected})}}",
            "ponumber": "@outputs('New_values')?['poNumber']", "invoicenumber": "@outputs('New_values')?['invoiceNumber']",
            "suppliertaxnumber": f"@{digits("outputs('New_values')?['supplierTaxNumber']")}", "invoicedate": "@outputs('New_values')?['invoiceDate']"}, after("Log_corrected")),
        "Log_corrected": log_row("Corrected", "Checked again", invoice_id=ROW_ID,
                                 changes="@{string(body('Changes'))}", **said),
    }
    approve = {
        "Save_approved": update_row({"status": status("Approved")}, {}),
        "Log_approved": log_row("Approved", "Approved", invoice_id=ROW_ID, run_after=after("Save_approved"), **said),
        "Post_the_approved_invoice": run_child(posting.FLOW_ID, f"@{ROW_ID}", after("Log_approved")),
    }
    reject = {
        "Save_rejected": update_row({"status": status("Rejected")}, {}),
        "Log_rejected": log_row("Rejected", "Rejected", invoice_id=ROW_ID, run_after=after("Save_rejected"), **said),
        **move_pdf("Rejected", after("Log_rejected")),
        "Save_new_PDF_link": update_row({"pdfurl": f"@{moved_pdf_url('Rejected')}"}, after("Move_PDF_to_Rejected")),
        # The supplier is told even when the PDF could not be moved.
        "Tell_the_supplier": run_child(query.FLOW_ID, f"@{ROW_ID}", after("Save_new_PDF_link", on=ANY)),
    }
    ask_supplier = {"Log_query_requested": log_row("Query requested", "Query supplier", invoice_id=ROW_ID, **said),
                    "Ask_the_supplier": run_child(query.FLOW_ID, f"@{ROW_ID}", after("Log_query_requested"))}
    decision = f"@{DATA}?['decision']"
    return {
        "New_values": {"type": "Compose", "runAfter": {}, "inputs": {f: new_value(f) for f in EDITABLE}},
        "Compared": {"type": "Select", "runAfter": after("New_values"), "inputs": {
            "from": f"@createArray({', '.join(f"'{f}'" for f in EDITABLE)})",
            "select": {"field": "@item()", "before": f"@{INV}?[item()]", "after": "@outputs('New_values')?[item()]"}}},
        "Changes": {"type": "Query", "runAfter": after("Compared"), "inputs": {
            "from": "@body('Compared')", "where": "@not(equals(item()?['before'], item()?['after']))"}},
        "Was_it_corrected": {"type": "If", "runAfter": after("Changes"), "actions": correct,
            "expression": {"or": [{"equals": [decision, "recheck"]},
                {"and": [{"equals": [decision, "approve"]}, {"greater": ["@length(body('Changes'))", 0]}]}]},
            "else": {"actions": {"Decision": {"type": "Switch", "runAfter": {}, "expression": decision, "default": {"actions": {}}, "cases": {
                "Approve": {"case": "approve", "actions": approve}, "Reject": {"case": "reject", "actions": reject},
                "Query": {"case": "query", "actions": ask_supplier}}}}}},
    }


def build() -> dict:
    nobody = {"Tell_the_channel_nobody_answered": channel_message(
        f"<p>No decision yet: {invoice_name()}</p><p>The approval card could not be delivered, or nobody answered it. "
        "Nothing was posted. See the flow run for the reason.</p>")}
    actions = {
        "Respond": respond(),
        "Stage": {"type": "InitializeVariable", "runAfter": after("Respond"),
                  "inputs": {"variables": [{"name": "Stage", "type": "integer", "value": 1}]}},
        "Answer": {"type": "InitializeVariable", "runAfter": after("Stage"), "inputs": {"variables": [{"name": "Answer", "type": "object"}]}},
        "Invoice_row": invoice_row(after("Answer")),
        "Only_if_a_person_must_decide": {"type": "If", "runAfter": after("Invoice_row"), "else": {"actions": {}},
            "expression": {"and": [{"equals": [f"@{ROW}?['zhisong_status']", status("Validated")]},
                                   {"greater": [f"@coalesce({ROW}?['zhisong_approverlevel'], 0)", 0]}]},
            "actions": {
                "Prepare_the_card": {"type": "Scope", "runAfter": {}, "actions": prepare_steps()},
                "Until_answered": {"type": "Until", "runAfter": after("Prepare_the_card"), "actions": ask_steps(),
                                   "limit": {"count": 3, "timeout": "P29D"}, "expression": f"@or(not(empty({ANSWER})), greater({STAGE}, 3))"},
                "Was_it_answered": {"type": "If", "runAfter": after("Until_answered", on=ANY),
                    "expression": {"not": {"equals": [f"@empty({ANSWER})", True]}}, "else": {"actions": nobody}, "actions": {
                        # Somebody may have changed the invoice while the card was open.
                        "Row_now": connector(DATAVERSE, "GetItem", {"entityName": "zhisong_invoices", "recordId": f"@{ROW_ID}", "$select": "zhisong_status"}),
                        "Is_it_still_waiting": {"type": "If", "runAfter": after("Row_now"), "else": {"actions": {}}, "actions": decision_steps(),
                            "expression": {"equals": ["@outputs('Row_now')?['body/zhisong_status']", status("Awaiting approval")]}}}}}},
    }
    return clientdata(child_trigger("invoiceId", "ID of the invoice row that needs a decision"), actions, [XERO, DATAVERSE, SHAREPOINT, TEAMS],
                      ["ReminderHours", "EscalationHours", "DemoMode", "ApApproverEmail", "FinanceManagerEmail", "SiteUrl", "TeamId", "ChannelId"])
