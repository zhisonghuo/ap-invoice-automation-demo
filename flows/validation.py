"""AP - Validate invoice (child flow): Xero + earlier invoices -> rules engine -> decision and routing."""
from __future__ import annotations

from flows.common import (DATAVERSE, HIDE_INPUTS, RETRY, SHAREPOINT, TEAMS, XERO, after, channel_message, child_trigger,
                          clientdata, connector, env, html, log_row, respond, status)

NAME = "AP - Validate invoice"
DESCRIPTION = "Checks one invoice against its Xero purchase order and earlier invoices, then records and routes the decision."
FLOW_ID = "6f0c2c1e-5a0b-4c57-9d3e-2b1a7e9c1101"  # fixed, so that other flows can call it

ROW = "outputs('Invoice_row')?['body']"
ROW_ID = f"{ROW}?['zhisong_invoiceid']"
INV = "outputs('Invoice_data')"
PO = "outputs('PO')"
CONTACT = "outputs('Get_supplier')?['body']?['Contacts']?[0]"
DECISION = "body('Ask_the_rules_engine')"
STATUS_LABEL = "zhisong_status@OData.Community.Display.V1.FormattedValue"
SETTINGS = {"minConfidence": "MinConfidence", "priceTolerancePct": "PriceTolerancePct", "duplicateWindowDays": "DuplicateWindowDays",
            "gstRate": "GstRate", "gstRoundingTolerance": "GstRoundingTolerance", "approverLimit": "ApproverLimit"}
NOT_IN_A_XERO_URL = "?%*<>"  # Xero answers 500 instead of 404 when a PO number contains one of these
KEEP_BOTH = 2  # SharePoint: if a file with this name exists, add a number
INVOICE_NAME = f"<b>@{{{html(ROW + "?['zhisong_invoicenumber']")}}}</b> from @{{{html(ROW + "?['zhisong_suppliername']")}}}"


def item(*path: str) -> str:
    return "@item()" + "".join(f"?['{p}']" for p in path)


def xero(operation: str, parameters: dict, run_after: dict | None = None) -> dict:
    action = connector(XERO, operation, parameters, run_after)
    action["inputs"]["retryPolicy"] = RETRY
    return action


def update_row(columns: dict, run_after: dict) -> dict:
    return connector(DATAVERSE, "UpdateOnlyRecord", {"entityName": "zhisong_invoices", "recordId": f"@{ROW_ID}",
                     **{f"item/zhisong_{k}": v for k, v in columns.items()}}, run_after)


def build() -> dict:
    printed = f"coalesce({INV}?['poNumber'], '')"
    number = "outputs('PO_number_to_look_up')"
    unusable = ", ".join(f"contains({printed}, '{char}')" for char in NOT_IN_A_XERO_URL)
    check = {
        "Invoice_data": {"type": "Compose", "runAfter": {}, "inputs": f"@json({ROW}?['zhisong_extractedjson'])"},
        # Empty when there is no usable number: the rules engine then reports PO_NOT_FOUND and a person decides.
        "PO_number_to_look_up": {"type": "Compose", "runAfter": after("Invoice_data"), "inputs": f"@if(or({unusable}), '', {printed})"},
        "Has_PO_number": {"type": "If", "runAfter": after("PO_number_to_look_up"),
            "expression": {"not": {"equals": [f"@empty({number})", True]}}, "else": {"actions": {}},
            "actions": {"Get_PO": xero("GetPurchaseOrderByNumber", {"PurchaseOrder": f"@{number}"})}},
        # 404 = the PO does not exist. Any other error has no PurchaseOrders in it, so this step fails
        # and the invoice stays Received instead of being reported as PO_NOT_FOUND.
        "PO": {"type": "Compose", "runAfter": after("Has_PO_number", on=("Succeeded", "Failed")), "inputs":
            f"@if(empty({number}), null, if(equals(outputs('Get_PO')?['statusCode'], 404), null, outputs('Get_PO')['body']['PurchaseOrders'][0]))"},
        "PO_lines": {"type": "Select", "runAfter": after("PO"), "inputs": {
            "from": f"@coalesce({PO}?['LineItems'], json('[]'))", "select": {
                "itemCode": item("ItemCode"), "description": item("Description"),
                "quantity": item("Quantity"), "unitPrice": item("UnitAmount")}}},
        "If_the_PO_exists": {"type": "If", "runAfter": after("PO_lines"),
            "expression": {"not": {"equals": [f"@empty({PO})", True]}}, "else": {"actions": {}}, "actions": {
                "Get_supplier": xero("GetContact", {"ContactID": f"@{PO}?['Contact']?['ContactID']"}),
                # Bills typed straight into Xero count as earlier invoices too (last 12 months, first 100).
                "Get_supplier_bills": xero("FindInvoices", {
                    "ContactIDs": f"@{PO}?['Contact']?['ContactID']", "Statuses": "DRAFT,SUBMITTED,AUTHORISED,PAID",
                    "where": "Type==\"ACCPAY\" AND Date>=DateTime(@{formatDateTime(addDays(utcNow(), -365), 'yyyy,MM,dd')})",
                    "page": 1}, after("Get_supplier"))}},
        "Earlier_in_Xero": {"type": "Select", "runAfter": after("If_the_PO_exists"), "inputs": {
            "from": "@coalesce(outputs('Get_supplier_bills')?['body']?['Invoices'], json('[]'))", "select": {
                "supplierTaxNumber": f"@{CONTACT}?['TaxNumber']", "invoiceNumber": item("InvoiceNumber"), "total": item("Total"),
                "invoiceDate": "@take(coalesce(item()?['DateString'], ''), 10)", "status": "@concat('in Xero, ', item()?['Status'])"}}},
        "Get_items": xero("GetItems", {}, after("Earlier_in_Xero")),
        "Items_with_a_price": {"type": "Query", "runAfter": after("Get_items"), "inputs": {
            "from": "@outputs('Get_items')['body']['Items']", "where": "@not(equals(item()?['PurchaseDetails']?['UnitPrice'], null))"}},
        "Item_prices": {"type": "Select", "runAfter": after("Items_with_a_price"), "inputs": {
            "from": "@body('Items_with_a_price')", "select":
                "@concat('\"', replace(replace(item()?['Code'], '\\', '\\\\'), '\"', '\\\"'), '\":', string(item()?['PurchaseDetails']?['UnitPrice']))"}},
        # Only invoices that arrived before this one: of two copies, the first stays valid.
        "Earlier_invoices": connector(DATAVERSE, "ListRecords", {
            "entityName": "zhisong_invoices",
            "$select": "zhisong_suppliertaxnumber,zhisong_invoicenumber,zhisong_total,zhisong_invoicedate,zhisong_status",
            "$filter": f"zhisong_suppliertaxnumber eq '@{{replace(coalesce({ROW}?['zhisong_suppliertaxnumber'], ''), '''', '''''')}}'"
                       f" and zhisong_status ne {status('Rejected')} and zhisong_status ne {status('Query sent')}"
                       f" and createdon le @{{{ROW}?['createdon']}} and zhisong_invoiceid ne @{{{ROW_ID}}}",
            "$orderby": "createdon desc"}, after("Item_prices")),
        "Earlier_in_Dataverse": {"type": "Select", "runAfter": after("Earlier_invoices"), "inputs": {
            "from": "@outputs('Earlier_invoices')?['body/value']", "select": {
                "supplierTaxNumber": item("zhisong_suppliertaxnumber"), "invoiceNumber": item("zhisong_invoicenumber"),
                "total": item("zhisong_total"), "invoiceDate": item("zhisong_invoicedate"), "status": item(STATUS_LABEL)}}},
        "Ask_the_rules_engine": {"type": "Http", "runAfter": after("Earlier_in_Dataverse"), "inputs": {
            "method": "POST", "uri": f"@{{{env('FuncUrl')}}}/api/validate",
            "headers": {"x-functions-key": f"@{env('FuncKey')}", "Content-Type": "application/json"}, "retryPolicy": RETRY,
            "body": {"invoice": f"@{INV}",
                     "po": f"@if(empty({PO}), null, setProperty(setProperty(setProperty(setProperty(setProperty(json('{{}}'), 'status', {PO}?['Status']),"
                           f" 'contactName', {PO}?['Contact']?['Name']), 'contactTaxNumber', {CONTACT}?['TaxNumber']),"
                           f" 'subtotal', {PO}?['SubTotal']), 'lines', body('PO_lines')))",
                     "itemPrices": "@json(concat('{', join(body('Item_prices'), ','), '}'))",
                     "priorInvoices": "@union(body('Earlier_in_Dataverse'), body('Earlier_in_Xero'))",
                     "settings": {k: f"@{env(v)}" for k, v in SETTINGS.items()}}}, **HIDE_INPUTS},
        "Reasons": {"type": "Select", "runAfter": after("Ask_the_rules_engine"), "inputs": {
            "from": f"@{DECISION}['reasons']", "select": "@concat(item()?['code'], ': ', item()?['detail'])"}},
        "Reason_codes": {"type": "Select", "runAfter": after("Reasons"), "inputs": {
            "from": f"@{DECISION}['reasons']", "select": "@item()?['code']"}},
        # Without an ABN or a number the engine's key is the same for every such invoice, so use the row ID.
        "Save_decision": update_row({
            "status": f"@if(equals({DECISION}['route'], 'auto_reject'), {status('Rejected')}, {status('Validated')})",
            "approverlevel": f"@{DECISION}['approverLevel']",
            "idempotencykey": f"@if(or(empty({INV}?['supplierTaxNumber']), empty({INV}?['invoiceNumber'])), {ROW_ID}, {DECISION}['idempotencyKey'])"},
            after("Reason_codes")),
        "Log_validated": log_row("Validated", f"@{{{DECISION}['route']}}", invoice_id=ROW_ID, run_after=after("Save_decision"),
            actor=f"@{{concat('Rules engine ', {DECISION}['rulesVersion'])}}", reasoncodes="@{join(body('Reason_codes'), ', ')}",
            comment="@{take(join(body('Reasons'), '; '), 4000)}", httpstatus="@outputs('Ask_the_rules_engine')['statusCode']",
            idempotencykey="@outputs('Save_decision')?['body/zhisong_idempotencykey']", payload=f"@{{string({DECISION})}}"),
    }

    site = env("SiteUrl")
    reject = {
        "Log_duplicate_rejected": log_row("Duplicate rejected", "Rejected", invoice_id=ROW_ID, actor="Automatic",
            reasoncodes="@{join(body('Reason_codes'), ', ')}", comment="@{take(join(body('Reasons'), '; '), 4000)}"),
        "Find_the_PDF": connector(SHAREPOINT, "GetFileMetadataByPath", {"dataset": f"@{site}",
            "path": f"@uriComponentToString(replace({ROW}?['zhisong_pdfurl'], {site}, ''))"}, after("Log_duplicate_rejected")),
        "Move_PDF_to_Rejected": connector(SHAREPOINT, "MoveFileAsync", {"dataset": f"@{site}",
            "parameters/sourceFileId": "@outputs('Find_the_PDF')?['body/Id']", "parameters/destinationDataset": f"@{site}",
            "parameters/destinationFolderPath": "/Invoices/Rejected", "parameters/nameConflictBehavior": KEEP_BOTH}, after("Find_the_PDF")),
        "Save_new_PDF_link": update_row({"pdfurl": f"@{{{site}}}@{{replace(outputs('Move_PDF_to_Rejected')?['body/Path'], ' ', '%20')}}"},
            after("Move_PDF_to_Rejected")),
        # Sent even when moving the file failed.
        "Tell_the_channel": channel_message(
            f"<p>Duplicate invoice rejected: {INVOICE_NAME}</p><p>@{{{html("join(body('Reasons'), '; ')")}}}</p>"
            f"<p>No bill was created in Xero. <a href=\"@{{coalesce(outputs('Save_new_PDF_link')?['body/zhisong_pdfurl'], {ROW}?['zhisong_pdfurl'])}}\">Open the PDF</a></p>",
            after("Save_new_PDF_link", on=("Succeeded", "Failed", "Skipped"))),
    }

    actions = {
        "Respond": respond(),
        "Invoice_row": connector(DATAVERSE, "GetItem", {"entityName": "zhisong_invoices", "recordId": "@triggerBody()?['text']"}, after("Respond")),
        "Only_if_still_Received": {"type": "If", "runAfter": after("Invoice_row"),
            "expression": {"equals": [f"@{ROW}?['zhisong_status']", status("Received")]}, "else": {"actions": {}}, "actions": {
                "Check_the_invoice": {"type": "Scope", "runAfter": {}, "actions": check},
                "Is_it_a_duplicate": {"type": "If", "runAfter": after("Check_the_invoice"),
                    "expression": {"equals": [f"@{DECISION}?['route']", "auto_reject"]}, "actions": reject, "else": {"actions": {}}},
                "Log_check_failed": log_row("Validated", "Failed", invoice_id=ROW_ID, actor="Automatic",
                    run_after=after("Check_the_invoice", on=("Failed", "TimedOut")),
                    comment="The check did not finish. See the flow run for the reason."),
                "Alert_check_failed": channel_message(
                    f"<p>Invoice check failed: {INVOICE_NAME}</p><p>Nothing was approved or posted. See the flow run for the reason.</p>",
                    after("Log_check_failed"))}},
    }
    return clientdata(child_trigger("invoiceId", "ID of the invoice row to check"), actions, [XERO, DATAVERSE, SHAREPOINT, TEAMS],
                      [*SETTINGS.values(), "FuncUrl", "FuncKey", "SiteUrl", "TeamId", "ChannelId"])
