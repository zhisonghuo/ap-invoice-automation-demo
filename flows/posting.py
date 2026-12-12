"""AP - Post to Xero (child flow): create the bill, attach the PDF, close the PO, file the PDF.

Safe to run again. Xero forgets an idempotency key after 6 minutes, so the flow first looks for the bill
and then does only the steps that are still missing.
"""
from __future__ import annotations

from flows.common import (DATAVERSE, ROW, ROW_ID, SHAREPOINT, TEAMS, XERO, after, channel_message, child_trigger, clientdata,
                          connector, env, html, invoice_name, invoice_row, item, json_key, log_row, move_pdf, moved_pdf_url,
                          pdf_path, respond, status, update_row, xero)

NAME = "AP - Post to Xero"
DESCRIPTION = "Creates the bill in Xero for one cleared invoice, attaches the PDF and marks the purchase order as billed."
FLOW_ID = "6f0c2c1e-5a0b-4c57-9d3e-2b1a7e9c1102"

INV = "outputs('Invoice_data')"
PO = "outputs('Get_PO')?['body']?['PurchaseOrders']?[0]"
CONTACT = "outputs('Get_supplier')?['body']?['Contacts']?[0]"
FOUND = "outputs('Find_existing_bill')?['body']?['Invoices']?[0]"
CREATED = "outputs('Create_bill')?['body']?['Invoices']?[0]"
BILL_ID = f"coalesce({FOUND}?['InvoiceID'], {CREATED}?['InvoiceID'])"
KEY = f"{ROW}?['zhisong_idempotencykey']"
GST_ON_EXPENSES = "INPUT"  # Xero (AU) tax type for 10% GST on purchases
ANY = ("Succeeded", "Failed", "Skipped", "TimedOut")


def num(field: str) -> str:
    return f"coalesce({INV}?['{field}'], 0)"


def differs(left: str, right: str, tolerance: str) -> str:
    return f"or(greater(sub({left}, {right}), {tolerance}), less(sub({left}, {right}), sub(0, {tolerance})))"


def first_problem() -> str:
    """Text of the first check that fails, or an empty string. A parked invoice is better than a wrong bill."""
    abn = f"replace(coalesce({CONTACT}?['TaxNumber'], ''), ' ', '')"
    checks = [
        (f"or(empty({INV}?['poNumber']), empty({CONTACT}?['ContactID']))", "'No purchase order in Xero, so the supplier and account are unknown.'"),
        # Must come before anything that uses FOUND: without a number, Xero returns all bills of the supplier.
        (f"empty({INV}?['invoiceNumber'])", "'The invoice has no number.'"),
        (f"not(equals({abn}, coalesce({ROW}?['zhisong_suppliertaxnumber'], '')))", "'The purchase order belongs to another supplier.'"),
        # Somebody may approve an invoice on a closed PO. Without an approval the PO must still be open.
        (f"and(not(equals({PO}?['Status'], 'AUTHORISED')), equals({ROW}?['zhisong_approverlevel'], 0), empty({FOUND}))",
         f"concat('The purchase order is ', {PO}?['Status'], '.')"),
        (f"empty({INV}?['invoiceDate'])", "'The invoice has no date.'"),
        (differs("outputs('Sum_of_lines')", num("subtotal"), "0.02"), "'The invoice lines do not add up to the subtotal.'"),
        (differs(num("gst"), f"mul({num('subtotal')}, {env('GstRate')})", env("GstRoundingTolerance")),
         "'The GST on the invoice is not what Xero would calculate.'"),
        (differs(num("total"), f"add({num('subtotal')}, {num('gst')})", "0.02"), "'Subtotal plus GST is not the total.'"),
    ]
    out = "''"
    for condition, message in reversed(checks):
        out = f"if({condition}, {message}, {out})"
    return f"@{out}"


def build() -> dict:
    read = {
        "Invoice_data": {"type": "Compose", "runAfter": {}, "inputs": f"@json({ROW}?['zhisong_extractedjson'])"},
        "Get_PO": xero("GetPurchaseOrderByNumber", {"PurchaseOrder": f"@{INV}?['poNumber']"}, after("Invoice_data")),
        "Get_supplier": xero("GetContact", {"ContactID": f"@{PO}?['Contact']?['ContactID']"}, after("Get_PO")),
        "Find_existing_bill": xero("FindInvoices", {"ContactIDs": f"@{PO}?['Contact']?['ContactID']",
            "InvoiceNumbers": f"@{INV}?['invoiceNumber']", "Statuses": "DRAFT,SUBMITTED,AUTHORISED,PAID",
            "where": "Type==\"ACCPAY\"", "page": 1}, after("Get_supplier")),
        "PO_lines_with_a_code": {"type": "Query", "runAfter": after("Find_existing_bill"), "inputs": {
            "from": f"@coalesce({PO}?['LineItems'], json('[]'))", "where": "@not(empty(item()?['ItemCode']))"}},
        "Account_pairs": {"type": "Select", "runAfter": after("PO_lines_with_a_code"), "inputs": {
            "from": "@body('PO_lines_with_a_code')", "select":
                f"@concat({json_key("item()?['ItemCode']")}, ':', {json_key("coalesce(item()?['AccountCode'], '')")})"}},
        # union() removes repeated pairs, for a PO with the same item on two lines.
        "Accounts": {"type": "Compose", "runAfter": after("Account_pairs"),
                     "inputs": "@json(concat('{', join(union(body('Account_pairs'), body('Account_pairs')), ','), '}'))"},
        # Account from the PO line with the same item, otherwise from the first PO line.
        "Bill_lines": {"type": "Select", "runAfter": after("Accounts"), "inputs": {"from": f"@{INV}?['lines']", "select": {
            "ItemCode": "@if(empty(outputs('Accounts')?[coalesce(item()?['itemCode'], '')]), null, item()?['itemCode'])",
            "Description": item("description"), "Quantity": item("quantity"), "UnitAmount": item("unitPrice"), "LineAmount": item("amount"),
            "AccountCode": f"@coalesce(outputs('Accounts')?[coalesce(item()?['itemCode'], '')], {PO}?['LineItems']?[0]?['AccountCode'])",
            "TaxType": GST_ON_EXPENSES}}},
        "Line_amounts": {"type": "Select", "runAfter": after("Bill_lines"), "inputs": {
            "from": f"@{INV}?['lines']", "select": "@coalesce(item()?['amount'], 0)"}},
        # Power Automate has no sum(); XPath does.
        "Sum_of_lines": {"type": "Compose", "runAfter": after("Line_amounts"), "inputs":
            "@xpath(xml(json(concat('{\"r\":{\"a\":', string(body('Line_amounts')), '}}'))), 'sum(/r/a)')"},
        "Problem": {"type": "Compose", "runAfter": after("Sum_of_lines"), "inputs": first_problem()},
    }

    days = f"int(first(split(string({env('DefaultPaymentDays')}), '.')))"
    post = {
        "Create_the_bill_if_missing": {"type": "If", "runAfter": {}, "expression": {"equals": [f"@empty({FOUND})", True]},
            "else": {"actions": {}}, "actions": {"Create_bill": xero("CreateBill", {
                "Idempotency-Key": f"@{KEY}", "body/Invoices": [{
                    "Type": "ACCPAY", "Status": "AUTHORISED", "LineAmountTypes": "Exclusive",
                    "Contact": {"ContactID": f"@{PO}?['Contact']?['ContactID']"},
                    "InvoiceNumber": f"@{INV}?['invoiceNumber']", "Reference": f"@{INV}?['poNumber']", "Date": f"@{INV}?['invoiceDate']",
                    "DueDate": f"@if(empty({INV}?['dueDate']), formatDateTime(addDays({INV}?['invoiceDate'], {days}), 'yyyy-MM-dd'), {INV}?['dueDate'])",
                    "LineItems": "@body('Bill_lines')"}]})}},
        # Saved at once, so that the row points to the bill even if a later step fails.
        "Save_bill_ID": update_row({"xerobillid": f"@{BILL_ID}"}, after("Create_the_bill_if_missing")),
        "Attach_the_PDF_if_missing": {"type": "If", "runAfter": after("Save_bill_ID"),
            "expression": {"not": {"equals": [f"@coalesce({FOUND}?['HasAttachments'], false)", True]}}, "else": {"actions": {}}, "actions": {
                "Get_PDF": connector(SHAREPOINT, "GetFileContentByPath", {"dataset": f"@{env('SiteUrl')}", "path": f"@{pdf_path()}", "inferContentType": True}),
                "Attach_PDF": xero("CreateBillAttachment", {"InvoiceID": f"@{BILL_ID}", "FileName": f"@last(split({pdf_path()}, '/'))",
                    "Idempotency-Key": f"@concat({KEY}, '-pdf')", "body": "@outputs('Get_PDF')?['body']"}, after("Get_PDF"))}},
        "Close_the_PO_if_open": {"type": "If", "runAfter": after("Attach_the_PDF_if_missing"),
            "expression": {"equals": [f"@{PO}?['Status']", "AUTHORISED"]}, "else": {"actions": {}}, "actions": {
                "Mark_PO_billed": xero("UpdatePurchaseOrderStatus", {"PurchaseOrder": f"@{PO}?['PurchaseOrderID']",
                    "Idempotency-Key": f"@concat({KEY}, '-po')", "body/Status": "BILLED"})}},
        **move_pdf("Posted", after("Close_the_PO_if_open")),
        # The invoice is posted once the bill, the attachment and the PO are done, wherever the PDF is filed.
        "Save_posted": update_row({"status": status("Posted"), "pdfurl": f"@{moved_pdf_url('Posted')}"},
                                  after("Close_the_PO_if_open") | after("Move_PDF_to_Posted", on=ANY)),
    }

    how = f"if(empty({CREATED}), 'Found the existing bill', 'Created the bill')"
    attempts = "@add(length(coalesce(actions('Create_bill')?['retryHistory'], json('[]'))), 1)"
    done = {"Log_posted": log_row("Posted", "OK", invoice_id=ROW_ID, actor="Automatic",
        comment=f"@{{{how}}}: @{{formatNumber(coalesce({CREATED}?['Total'], {FOUND}?['Total']), '0.00')}} AUD, due @{{take(coalesce({CREATED}?['DueDateString'], {FOUND}?['DueDateString'], ''), 10)}}"
                "@{if(equals(actions('Move_PDF_to_Posted')?['status'], 'Succeeded'), '', '. The PDF was not moved to Posted.')}",
        httpstatus="@coalesce(outputs('Create_bill')?['statusCode'], outputs('Find_existing_bill')?['statusCode'])",
        attempts=attempts, idempotencykey=f"@{KEY}", payload=f"@{{string(json(concat('{{\"billId\":\"', {BILL_ID}, '\"}}')))}}")}

    reason = ("if(not(empty(outputs('Problem'))), outputs('Problem'), "
              "if(equals(outputs('Get_PO')?['statusCode'], 404), 'There is no purchase order with this number in Xero.', if(equals(actions('Create_bill')?['status'], 'Failed'), "
              "concat('Xero did not accept the bill. ', outputs('Xero_said')), "
              "concat('Stopped at: ', if(empty(body('Failed_steps')), 'reading the purchase order, supplier or bills in Xero', "
              "replace(string(first(body('Failed_steps'))?['name']), '_', ' '))))))")
    parked = {
        "Failed_steps": {"type": "Query", "runAfter": {}, "inputs": {
            "from": "@result('Post_the_bill')", "where": "@equals(item()?['status'], 'Failed')"}},
        "Xero_said": {"type": "Compose", "runAfter": after("Failed_steps", on=ANY), "inputs":
            "@take(if(contains(string(outputs('Create_bill')?['body']), 'ValidationErrors'), "
            "string(outputs('Create_bill')?['body']?['Elements']?[0]?['ValidationErrors']), string(outputs('Create_bill')?['body'])), 1000)"},
        "Reason": {"type": "Compose", "runAfter": after("Xero_said", on=ANY), "inputs": f"@{reason}"},
        **move_pdf("Parked", after("Reason", on=ANY)),
        "Save_parked": update_row({"status": status("Write-back failed"), "pdfurl": f"@{moved_pdf_url('Parked')}"},
                                  after("Move_PDF_to_Parked", on=ANY)),
        "Log_write_back_failed": log_row("Write-back failed", "Parked", invoice_id=ROW_ID, run_after=after("Save_parked", on=ANY),
            actor="Automatic", comment="@{take(coalesce(outputs('Reason'), 'See the flow run for the reason.'), 4000)}",
            httpstatus="@outputs('Create_bill')?['statusCode']", attempts=attempts, idempotencykey=f"@{KEY}"),
        "Tell_the_channel": channel_message(
            f"<p>Not posted to Xero: {invoice_name()}</p><p>@{{{html("outputs('Reason')")}}}</p>"
            f"<p>@{{if(empty({BILL_ID}), 'No bill was created.', 'The bill exists in Xero, but a later step failed.')}} "
            f"<a href=\"@{{{moved_pdf_url('Parked')}}}\">Open the PDF</a></p>", after("Log_write_back_failed", on=ANY)),
    }

    row_status = f"@{ROW}?['zhisong_status']"
    actions = {
        "Respond": respond(),
        "Invoice_row": invoice_row(after("Respond")),
        "Only_if_cleared": {"type": "If", "runAfter": after("Invoice_row"), "else": {"actions": {}},
            "expression": {"or": [{"equals": [row_status, status("Approved")]}, {"equals": [row_status, status("Write-back failed")]},
                {"and": [{"equals": [row_status, status("Validated")]}, {"equals": [f"@{ROW}?['zhisong_approverlevel']", 0]}]}]},
            "actions": {
                "Read_and_check": {"type": "Scope", "runAfter": {}, "actions": read},
                "If_no_problem": {"type": "If", "runAfter": after("Read_and_check"), "else": {"actions": {}},
                    "expression": {"equals": ["@outputs('Problem')", ""]},
                    "actions": {"Post_the_bill": {"type": "Scope", "runAfter": {}, "actions": post}}},
                "Was_it_posted": {"type": "If", "runAfter": after("If_no_problem", on=ANY),
                    "expression": {"equals": ["@actions('Save_posted')?['status']", "Succeeded"]},
                    "actions": done, "else": {"actions": parked}}}},
    }
    return clientdata(child_trigger("invoiceId", "ID of the cleared invoice row to post"), actions, [XERO, DATAVERSE, SHAREPOINT, TEAMS],
                      ["GstRate", "GstRoundingTolerance", "DefaultPaymentDays", "SiteUrl", "TeamId", "ChannelId"])
