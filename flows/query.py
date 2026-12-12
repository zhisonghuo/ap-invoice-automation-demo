"""AP - Supplier query (child flow): the AI agent drafts an email, the AP officer checks it, the flow sends it.

Starts after an approver chose Reject or Query supplier. Nothing is sent without a person pressing Send.
"""
from __future__ import annotations

import json
from pathlib import Path

from flows.common import (COPILOT, DATAVERSE, OUTLOOK, ROW, ROW_ID, TEAMS, XERO, after, ask_in_teams, channel_message, child_trigger,
                          clientdata, connector, env, fill, html, invoice_name, invoice_row, item, log_row, plain, respond, status,
                          step, supplier_filter, update_row, xero)
from setup.agent_setup import SCHEMA_NAME as AGENT

NAME = "AP - Supplier query"
DESCRIPTION = "Lets the AI agent draft an email to the supplier, asks the AP officer to check it in Teams, and sends it."
FLOW_ID = "6f0c2c1e-5a0b-4c57-9d3e-2b1a7e9c1104"
CARD_FILE = Path(__file__).resolve().parent.parent / "solution-assets" / "cards" / "supplier-email.json"

INV = "outputs('Invoice_data')"
DECISION_LOG = "outputs('Last_decision')?['body/value']?[0]"
IS_QUERY = f"equals({DECISION_LOG}?['zhisong_step'], {step('Query requested')})"
DRAFT = "outputs('Draft')"
ANSWER = "outputs('Check_the_email')?['body']"
DATA = f"{ANSWER}?['data']"
REPLY = "string(last(coalesce(outputs('Ask_the_agent')?['body']?['responses'], json('[]'))))"
TIME_TO_CHECK = "P7D"
ANY = ("Succeeded", "Failed", "Skipped", "TimedOut")
NEW_LINE = "decodeUriComponent('%0A')"


def message() -> dict:
    """What the agent gets. agent/instructions.md describes the same fields."""
    amounts = {k: f"@{INV}?['{k}']" for k in ("subtotal", "gst", "total")}
    return {"decision": f"@if({IS_QUERY}, 'query', 'reject')", "supplier": f"@{ROW}?['zhisong_suppliername']",
            "invoiceNumber": f"@{INV}?['invoiceNumber']", "poNumber": f"@{INV}?['poNumber']", "invoiceDate": f"@{INV}?['invoiceDate']",
            "currency": f"@{INV}?['currency']", **amounts, "problems": "@body('Problems')",
            "approverComment": f"@{DECISION_LOG}?['zhisong_comment']"}


def card() -> dict:
    values = {
        "heading": "'Check the email to the supplier'",
        "supplier": plain(f"{ROW}?['zhisong_suppliername']"), "invoiceNumber": plain(f"coalesce({INV}?['invoiceNumber'], 'without a number')"),
        "total": f"if(equals({INV}?['total'], null), 'total not read', formatNumber({INV}?['total'], 'N2'))", "currency": plain(f"{INV}?['currency']"),
        "decisionLine": f"concat(if({IS_QUERY}, '**Query the supplier**', '**Rejected**'), ', decided by ', {plain(f"{DECISION_LOG}?['zhisong_actor']")}, "
                        f"if(empty({DECISION_LOG}?['zhisong_comment']), '', concat(': ', {plain(f"{DECISION_LOG}?['zhisong_comment']")})))",
        "reasons": f"join(body('Reason_lines'), {NEW_LINE})",
        "draftNote": f"if({DRAFT}?['fromAgent'], 'An AI agent wrote this draft. Check it and change it if needed. It is sent only when you press Send.', "
                     "'The AI draft is not available. Please write the message yourself.')",
        "to": "coalesce(outputs('Find_supplier')?['body']?['Contacts']?[0]?['EmailAddress'], '')",
        "subject": f"string(coalesce({DRAFT}?['subject'], ''))", "body": f"string(coalesce({DRAFT}?['body'], ''))",
        "pdf": f"string({ROW}?['zhisong_pdfurl'])",
    }
    return fill(json.loads(CARD_FILE.read_text(encoding="utf-8")), values)


def draft_steps() -> dict:
    reason = item("detail")[1:]
    ask = connector(COPILOT, "ExecuteCopilotAsyncV2", {
        "Copilot": AGENT, "body/notificationUrl": "@listCallbackUrl()", "body/message": "@string(outputs('Message'))"},
        after("Message"), limit={"timeout": "PT3M"})
    return {
        "Invoice_data": {"type": "Compose", "runAfter": {}, "inputs": f"@json({ROW}?['zhisong_extractedjson'])"},
        "Last_check": connector(DATAVERSE, "ListRecords", {
            "entityName": "zhisong_invoicedecisionlogs", "$select": "zhisong_payload", "$orderby": "createdon desc", "$top": 1,
            "$filter": f"_zhisong_invoice_value eq @{{{ROW_ID}}} and zhisong_step eq {step('Validated')} and zhisong_payload ne null"},
            after("Invoice_data")),
        "Reasons": {"type": "Compose", "runAfter": after("Last_check"),
                    "inputs": "@json(outputs('Last_check')?['body/value']?[0]?['zhisong_payload'])?['reasons']"},
        "Problems": {"type": "Select", "runAfter": after("Reasons"), "inputs": {
            "from": "@outputs('Reasons')", "select": f"@concat(item()?['code'], ': ', {reason})"}},
        "Reason_lines": {"type": "Select", "runAfter": after("Problems"), "inputs": {
            "from": "@outputs('Reasons')", "select": f"@concat('- **', item()?['code'], '**: ', {plain(reason)})"}},
        # The address comes from Xero, never from the invoice: a false invoice would carry a false address.
        "Find_supplier": xero("FindContacts", {"where": supplier_filter()}, after("Reason_lines")),
        "Message": {"type": "Compose", "runAfter": after("Find_supplier", on=("Succeeded", "Failed")), "inputs": message()},
        "Ask_the_agent": {**ask, "type": "OpenApiConnectionWebhook"},
        # From the first { to the last }, in case the model adds text around its answer. Fails when it is not JSON.
        "Read_the_answer": {"type": "Compose", "runAfter": after("Ask_the_agent"), "inputs":
            f"@json(substring({REPLY}, indexOf({REPLY}, '{{'), add(sub(lastIndexOf({REPLY}, '}}'), indexOf({REPLY}, '{{')), 1)))"},
        "Draft": {"type": "Compose", "runAfter": after("Read_the_answer", on=ANY), "inputs":
            "@if(or(empty(outputs('Read_the_answer')?['subject']), empty(outputs('Read_the_answer')?['body'])), "
            f"json(concat('{{\"fromAgent\":false,\"body\":\"\",\"subject\":', string(createArray(concat('Invoice ', coalesce({INV}?['invoiceNumber'], '')))), '}}')), "
            "setProperty(outputs('Read_the_answer'), 'fromAgent', true))"},
        "Log_drafted": log_row("Query drafted", "@{if(outputs('Draft')?['fromAgent'], 'Drafted', 'No draft')}", invoice_id=ROW_ID, run_after=after("Draft"),
                               actor="Supplier Query Assistant (AI)", payload="@{string(outputs('Draft'))}"),
    }


def send_steps() -> dict:
    text = f"replace({html(f"{DATA}?['body']")}, decodeUriComponent('%0D'), '')"
    final = [("subject", f"{DRAFT}?['subject']"), ("body", f"{DRAFT}?['body']")]
    return {
        "Send_the_email": connector(OUTLOOK, "SharedMailboxSendEmailV2", {
            "emailMessage/MailboxAddress": f"@{env('SharedMailbox')}", "emailMessage/To": f"@trim({DATA}?['to'])",
            "emailMessage/Subject": f"@{DATA}?['subject']", "emailMessage/Body": f"<p>@{{replace({text}, {NEW_LINE}, '<br>')}}</p>",
            "emailMessage/Importance": "Normal"}),
        "Compared": {"type": "Select", "runAfter": after("Send_the_email"), "inputs": {
            "from": f"@createArray({', '.join(f"'{name}'" for name, _ in final)})",
            "select": {"field": "@item()", "before": f"@{DRAFT}?[item()]", "after": f"@{DATA}?[item()]"}}},
        "Changes": {"type": "Query", "runAfter": after("Compared"), "inputs": {
            "from": "@body('Compared')", "where": f"@not(equals(replace(string(item()?['before']), decodeUriComponent('%0D'), ''), replace(string(item()?['after']), decodeUriComponent('%0D'), '')))"}},
        # The email is out: save the status first, then the log.
        "Is_the_invoice_on_hold": {"type": "If", "runAfter": after("Changes"), "else": {"actions": {}},
            "expression": {"equals": [f"@{IS_QUERY}", True]}, "actions": {"Save_query_sent": update_row({"status": status("Query sent")}, {})}},
        "Log_sent": log_row("Email sent", "Sent", invoice_id=ROW_ID, run_after=after("Is_the_invoice_on_hold", on=ANY),
                            actor=f"@{{{ANSWER}?['responder']?['displayName']}} (@{{coalesce({ANSWER}?['responder']?['email'], {ANSWER}?['responder']?['userPrincipalName'])}})",
                            comment=f"To @{{trim({DATA}?['to'])}}: @{{{DATA}?['subject']}}", changes="@{if(empty(body('Changes')), '', string(body('Changes')))}",
                            payload=f"@{{string(setProperty(setProperty(setProperty(json('{{}}'), 'to', trim({DATA}?['to'])), 'subject', {DATA}?['subject']), 'body', {DATA}?['body']))}}"),
    }


def not_sent_steps() -> dict:
    why = f"if(equals({DATA}?['decision'], 'discard'), 'The AP officer discarded the email.', if(equals({DATA}?['decision'], 'send'), 'Outlook did not accept the email.', 'Nobody checked the email in time, or the card was not delivered.'))"
    return {
        "Log_not_sent": log_row("Query drafted", "Not sent", invoice_id=ROW_ID, actor="Automatic", comment=f"@{{{why}}}"),
        "Tell_the_channel": channel_message(
            f"<p>No email was sent to the supplier: {invoice_name()}</p><p>@{{{why}}} "
            f"@{{if({IS_QUERY}, 'The invoice goes back to the approver.', 'The invoice stays rejected.')}}</p>", after("Log_not_sent", on=ANY)),
        # Received starts the checks again, so the approver gets a new card and the invoice cannot get stuck.
        "Is_it_still_on_hold": {"type": "If", "runAfter": after("Tell_the_channel", on=ANY), "else": {"actions": {}},
            "expression": {"equals": [f"@{IS_QUERY}", True]}, "actions": {"Back_to_the_approver": update_row({"status": status("Received")}, {})}},
    }


def build() -> dict:
    row_status = f"@{ROW}?['zhisong_status']"
    actions = {
        "Respond": respond(),
        "Invoice_row": invoice_row(after("Respond")),
        "Last_decision": connector(DATAVERSE, "ListRecords", {
            "entityName": "zhisong_invoicedecisionlogs", "$select": "zhisong_step,zhisong_comment,zhisong_actor", "$orderby": "createdon desc", "$top": 1,
            "$filter": f"_zhisong_invoice_value eq @{{{ROW_ID}}} and (zhisong_step eq {step('Rejected')} or zhisong_step eq {step('Query requested')})"},
            after("Invoice_row")),
        "Only_after_a_decision": {"type": "If", "runAfter": after("Last_decision"), "else": {"actions": {}},
            "expression": {"or": [
                {"and": [{"equals": [row_status, status("Rejected")]}, {"equals": [f"@{DECISION_LOG}?['zhisong_step']", step("Rejected")]}]},
                {"and": [{"equals": [row_status, status("Awaiting approval")]}, {"equals": [f"@{DECISION_LOG}?['zhisong_step']", step("Query requested")]}]}]},
            "actions": {
                "Write_the_draft": {"type": "Scope", "runAfter": {}, "actions": draft_steps()},
                "Card": {"type": "Compose", "runAfter": after("Write_the_draft"), "inputs": card()},
                "Check_the_email": ask_in_teams(f"@{env('ApApproverEmail')}", "@string(outputs('Card'))",
                    f"Thank you. Your answer about invoice @{{{plain(f"{INV}?['invoiceNumber']")}}} was recorded.", after("Card"), TIME_TO_CHECK),
                "Send_or_not": {"type": "If", "runAfter": after("Check_the_email", on=ANY), "else": {"actions": {}},
                    "expression": {"equals": [f"@{DATA}?['decision']", "send"]}, "actions": send_steps()},
                "Was_it_sent": {"type": "If", "runAfter": after("Send_or_not", on=ANY), "actions": {}, "else": {"actions": not_sent_steps()},
                    "expression": {"equals": ["@actions('Send_the_email')?['status']", "Succeeded"]}}}},
    }
    return clientdata(child_trigger("invoiceId", "ID of the rejected or queried invoice row"), actions, [COPILOT, XERO, DATAVERSE, OUTLOOK, TEAMS],
                      ["ApApproverEmail", "SharedMailbox", "TeamId", "ChannelId"])
