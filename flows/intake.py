"""AP - Invoice intake: shared mailbox -> SharePoint -> Document Intelligence -> Dataverse."""
from __future__ import annotations

from flows import validation
from flows.common import (DATAVERSE, HIDE_INPUTS, RETRY, TEAMS, after, channel_message, clientdata, connector, digits, env, html, log_row,
                          run_child, status)

NAME = "AP - Invoice intake"
DESCRIPTION = "Reads PDF invoices from the shared mailbox, extracts the fields and creates one invoice row per PDF."
DI_VERSION = "2024-11-30"
PDF = "items('For_each_PDF')"
F = "outputs('Fields')"
EXISTING = "outputs('Find_existing_row')?['body/value']?[0]"
RECEIVED = "triggerOutputs()?['body/receivedDateTime']"
# contract field -> Document Intelligence field; the six the LOW_CONFIDENCE rule checks, plus the name
DI_FIELDS = {"supplierTaxNumber": "VendorTaxId", "invoiceNumber": "InvoiceId", "invoiceDate": "InvoiceDate",
             "poNumber": "PurchaseOrder", "total": "InvoiceTotal", "gst": "TotalTax", "supplierName": "VendorName"}


def text(field: str) -> str:
    return f"@coalesce({F}?['{field}']?['valueString'], {F}?['{field}']?['content'])"


def amount(field: str) -> str:
    return f"@{F}?['{field}']?['valueCurrency']?['amount']"


def line(field: str, *path: str) -> str:
    return f"@item()?['valueObject']?['{field}']" + "".join(f"?['{p}']" for p in path)


def build() -> dict:
    trigger = {"When_an_invoice_email_arrives": {
        **connector("shared_office365", "SharedMailboxOnNewEmailV2",
                    {"mailboxAddress": f"@{env('SharedMailbox')}", "folderId": "Inbox", "includeAttachments": True, "hasAttachments": False}),
        "recurrence": {"frequency": "Minute", "interval": 1}, "splitOn": "@triggerOutputs()?['body/value']"}}
    del trigger["When_an_invoice_email_arrives"]["runAfter"]

    di = env("DiEndpoint")
    key_header = {"Ocp-Apim-Subscription-Key": f"@{env('DiKey')}"}

    extract = {
        "Save_PDF_to_Inbox": connector("shared_sharepointonline", "CreateFile", {
            "dataset": f"@{env('SiteUrl')}",
            "folderPath": f"/Invoices/Inbox/@{{formatDateTime({RECEIVED}, 'yyyy-MM-dd')}}",
            "name": f"@{{formatDateTime({RECEIVED}, 'HHmmss')}}-@{{replace(replace({PDF}?['name'], '#', ''), '%', '')}}",
            "body": f"@base64ToBinary({PDF}?['contentBytes'])"},
            runtimeConfiguration={"contentTransfer": {"transferMode": "Chunked"}}),
        "Start_reading_the_PDF": {"type": "Http", "runAfter": after("Save_PDF_to_Inbox"), "inputs": {
            "method": "POST", "headers": {**key_header, "Content-Type": "application/json"},
            "uri": f"@{{{di}}}@{{if(endsWith({di}, '/'), '', '/')}}documentintelligence/documentModels/prebuilt-invoice:analyze?api-version={DI_VERSION}",
            "body": {"base64Source": f"@{PDF}?['contentBytes']"}, "retryPolicy": RETRY},
            "operationOptions": "DisableAsyncPattern", **HIDE_INPUTS},
        "Wait_for_the_result": {"type": "Until", "runAfter": after("Start_reading_the_PDF"),
            "expression": "@contains(createArray('succeeded', 'failed'), coalesce(body('Get_result')?['status'], 'running'))",
            "limit": {"count": 20, "timeout": "PT3M"}, "actions": {
                "Wait_5_seconds": {"type": "Wait", "runAfter": {}, "inputs": {"interval": {"count": 5, "unit": "Second"}}},
                "Get_result": {"type": "Http", "runAfter": after("Wait_5_seconds"), "inputs": {
                    "method": "GET", "uri": "@{outputs('Start_reading_the_PDF')?['headers']?['Operation-Location']}",
                    "headers": key_header, "retryPolicy": RETRY}, **HIDE_INPUTS}}},
        # No ?[] here on purpose: no result means this fails and the failure is logged.
        "Fields": {"type": "Compose", "runAfter": after("Wait_for_the_result"),
                   "inputs": "@body('Get_result')['analyzeResult']['documents'][0]['fields']"},
        "Invoice_lines": {"type": "Select", "runAfter": after("Fields"), "inputs": {
            "from": f"@coalesce({F}?['Items']?['valueArray'], json('[]'))", "select": {
                "description": f"@coalesce({line('Description', 'valueString')[1:]}, '')",
                "itemCode": f"@coalesce({line('ProductCode', 'valueString')[1:]}, '')",
                "quantity": line("Quantity", "valueNumber"),
                "unitPrice": line("UnitPrice", "valueCurrency", "amount"),
                "amount": line("Amount", "valueCurrency", "amount")}}},
        "Invoice": {"type": "Compose", "runAfter": after("Invoice_lines"), "inputs": {
            "supplierName": text("VendorName"), "supplierTaxNumber": text("VendorTaxId"), "invoiceNumber": text("InvoiceId"),
            "invoiceDate": f"@{F}?['InvoiceDate']?['valueDate']", "dueDate": f"@{F}?['DueDate']?['valueDate']", "poNumber": text("PurchaseOrder"), "currency": "AUD",
            "subtotal": amount("SubTotal"), "gst": amount("TotalTax"), "total": amount("InvoiceTotal"),
            "lines": "@body('Invoice_lines')",
            "fieldConfidence": {k: f"@{F}?['{v}']?['confidence']" for k, v in DI_FIELDS.items()}}},
        "Lowest_confidence": {"type": "Compose", "runAfter": after("Invoice"), "inputs": "@min(" + ", ".join(
            f"coalesce({F}?['{v}']?['confidence'], 0)" for k, v in DI_FIELDS.items() if k != "supplierName") + ")"},
        "Create_invoice_row": connector(DATAVERSE, "CreateRecord", {
            "entityName": "zhisong_invoices",
            "item/zhisong_name": "@{coalesce(outputs('Invoice')?['supplierName'], 'Unknown supplier')} - @{coalesce(outputs('Invoice')?['invoiceNumber'], 'no number')}",
            **{f"item/zhisong_{col}": f"@outputs('Invoice')?['{field}']" for col, field in {
                "suppliername": "supplierName", "invoicenumber": "invoiceNumber",
                "invoicedate": "invoiceDate", "ponumber": "poNumber", "subtotal": "subtotal", "gst": "gst", "total": "total"}.items()},
            "item/zhisong_suppliertaxnumber": f"@{digits("outputs('Invoice')?['supplierTaxNumber']")}",
            "item/zhisong_status": status("Received"), "item/zhisong_minconfidence": "@outputs('Lowest_confidence')",
            "item/zhisong_extractedjson": "@{string(outputs('Invoice'))}", "item/zhisong_intakekey": "@outputs('Intake_key')",
            "item/zhisong_pdfurl": f"@{{{env('SiteUrl')}}}@{{replace(outputs('Save_PDF_to_Inbox')?['body/Path'], ' ', '%20')}}"},
            after("Lowest_confidence")),
        "Log_extracted": log_row("Extracted", "OK", invoice_id="outputs('Create_invoice_row')?['body/zhisong_invoiceid']",
            run_after=after("Create_invoice_row"), actor="@triggerOutputs()?['body/from']",
            comment=f"@{{{PDF}?['name']}} | lowest confidence @{{outputs('Lowest_confidence')}}"),
    }

    per_pdf = {
        "Intake_key": {"type": "Compose", "runAfter": {}, "inputs":
            f"@take(concat(triggerOutputs()?['body/internetMessageId'], '|', {PDF}?['name'], '|', string(length({PDF}?['contentBytes']))), 400)"},
        "Find_existing_row": connector(DATAVERSE, "ListRecords", {
            "entityName": "zhisong_invoices", "$select": "zhisong_invoiceid,zhisong_status",
            "$filter": "zhisong_intakekey eq '@{replace(outputs('Intake_key'), '''', '''''')}'", "$top": 1}, after("Intake_key")),
        "Only_if_this_PDF_is_new": {"type": "If", "runAfter": after("Find_existing_row"),
            "expression": {"equals": ["@length(outputs('Find_existing_row')?['body/value'])", 0]}, "else": {"actions": {}}, "actions": {
                "Read_the_invoice": {"type": "Scope", "runAfter": {}, "actions": extract},
                "Log_reading_failed": log_row("Extracted", "Failed", run_after=after("Read_the_invoice", on=("Failed", "TimedOut")),
                    actor="@triggerOutputs()?['body/from']", comment=f"Could not read @{{{PDF}?['name']}}. See the flow run for the reason."),
                "Tell_the_channel_not_read": channel_message(
                    f"<p>A PDF could not be read: <b>@{{{html(f"{PDF}?['name']")}}}</b> from @{{{html("triggerOutputs()?['body/from']")}}}</p>"
                    "<p>It is not in the process. Open it in the shared mailbox and handle it by hand, or ask the sender for a clear copy.</p>",
                    after("Log_reading_failed", on=("Succeeded", "Failed")))}},
        # A new row, or a row from an earlier run that was never validated (so a re-run can continue).
        "Row_to_validate": {"type": "Compose", "runAfter": after("Only_if_this_PDF_is_new"), "inputs":
            "@coalesce(outputs('Create_invoice_row')?['body/zhisong_invoiceid'], "
            f"if(equals({EXISTING}?['zhisong_status'], {status('Received')}), {EXISTING}?['zhisong_invoiceid'], ''), '')"},
        "If_there_is_a_row": {"type": "If", "runAfter": after("Row_to_validate"),
            "expression": {"not": {"equals": ["@outputs('Row_to_validate')", ""]}}, "else": {"actions": {}},
            "actions": {"Validate_invoice": run_child(validation.FLOW_ID, "@outputs('Row_to_validate')")}},
    }

    actions = {
        "PDF_attachments": {"type": "Query", "runAfter": {}, "inputs": {
            "from": "@coalesce(triggerOutputs()?['body/attachments'], json('[]'))",
            "where": "@endsWith(toLower(coalesce(item()?['name'], '')), '.pdf')"}},
        "Any_PDF": {"type": "If", "runAfter": after("PDF_attachments"),
            "expression": {"greater": ["@length(body('PDF_attachments'))", 0]},
            "actions": {"For_each_PDF": {"type": "Foreach", "runAfter": {}, "foreach": "@body('PDF_attachments')", "actions": per_pdf,
                                         "runtimeConfiguration": {"concurrency": {"repetitions": 1}}}},
            "else": {"actions": {"Log_skipped": log_row("Extracted", "Skipped - no PDF", actor="@triggerOutputs()?['body/from']",
                                                         comment="@take(coalesce(triggerOutputs()?['body/subject'], '(no subject)'), 200)")}}},
    }
    return clientdata(trigger, actions, ["shared_office365", "shared_sharepointonline", DATAVERSE, TEAMS],
                      ["SharedMailbox", "SiteUrl", "DiEndpoint", "DiKey", "TeamId", "ChannelId"])
