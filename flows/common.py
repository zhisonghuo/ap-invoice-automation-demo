"""Building blocks shared by the flow definitions."""
from __future__ import annotations

import re

from setup.dataverse_setup import DECISION_STEPS, ENV_VARS, INVOICE_STATUS, OPTION_PREFIX

# connector -> (connection reference, display name, .env key holding the connection ID)
CONNECTORS = {
    "shared_office365": ("zhisong_apoutlook", "AP Invoice - Outlook", "CONN_OFFICE365"),
    "shared_sharepointonline": ("zhisong_apsharepoint", "AP Invoice - SharePoint", "CONN_SHAREPOINT"),
    "shared_commondataserviceforapps": ("zhisong_apdataverse", "AP Invoice - Dataverse", "CONN_DATAVERSE"),
    "shared_teams": ("zhisong_apteams", "AP Invoice - Teams", "CONN_TEAMS"),
    "shared_xero": ("zhisong_apxero", "AP Invoice - Xero", "CONN_XERO"),
    "shared_microsoftcopilotstudio": ("zhisong_apcopilot", "AP Invoice - Copilot Studio", "CONN_COPILOT"),
}
OUTLOOK, SHAREPOINT, DATAVERSE, TEAMS, XERO, COPILOT = CONNECTORS
# The custom connector's API name differs per environment: flows/deploy.py fills it in from .env.
XERO_API = "{{XERO_API_NAME}}"
RETRY = {"type": "exponential", "count": 3, "interval": "PT5S"}
HIDE_INPUTS = {"runtimeConfiguration": {"secureData": {"properties": ["inputs"]}}}  # keys stay out of the run history
ENV_BY_NAME = {v.name: v for v in ENV_VARS}
FLOW_TYPES = {"text": "String", "number": "Float", "yesno": "Bool"}


def status(name: str) -> int:
    return OPTION_PREFIX * 10000 + INVOICE_STATUS.index(name)


def step(name: str) -> int:
    return OPTION_PREFIX * 10000 + DECISION_STEPS.index(name)


def env_param(name: str) -> str:
    """Flow parameter name of an environment variable, as the designer writes it."""
    v = ENV_BY_NAME[name]
    return f"{v.label} ({v.schema_name})"


def env(name: str) -> str:
    """Expression (without the leading @) that reads an environment variable."""
    return f"parameters('{env_param(name)}')"


def after(*names: str, on: tuple[str, ...] = ("Succeeded",)) -> dict:
    return {n: list(on) for n in names}


def api_name(api: str) -> str:
    return XERO_API if api == XERO else api


def connector(api: str, operation: str, parameters: dict, run_after: dict | None = None, **extra) -> dict:
    return {"type": "OpenApiConnection", "runAfter": run_after or {}, "inputs": {
        "host": {"connectionName": api, "operationId": operation, "apiId": f"/providers/Microsoft.PowerApps/apis/{api_name(api)}"},
        "parameters": parameters, "authentication": "@parameters('$authentication')"}, **extra}


def log_row(step_name: str, outcome: str, *, invoice_id: str | None = None, run_after: dict | None = None, **columns) -> dict:
    """Create one decision log row. `columns` are zhisong_ column names without the prefix."""
    item = {"item/zhisong_name": f"{step_name} - {outcome}", "item/zhisong_step": step(step_name), "item/zhisong_outcome": outcome}
    item |= {f"item/zhisong_{k}": v for k, v in columns.items()}
    if invoice_id:
        item["item/zhisong_Invoice@odata.bind"] = f"/zhisong_invoices(@{{{invoice_id}}})"
    return connector(DATAVERSE, "CreateRecord", {"entityName": "zhisong_invoicedecisionlogs", **item}, run_after)


ROW = "outputs('Invoice_row')?['body']"
ROW_ID = f"{ROW}?['zhisong_invoiceid']"
KEEP_BOTH = 2  # SharePoint: if a file with this name exists, add a number


def item(*path: str) -> str:
    return "@item()" + "".join(f"?['{p}']" for p in path)


def json_key(expression: str) -> str:
    """Concat arguments that write `expression` as a quoted JSON key or text."""
    return f"'\"', replace(replace({expression}, '\\', '\\\\'), '\"', '\\\"'), '\"'"


def invoice_row(run_after: dict) -> dict:
    return connector(DATAVERSE, "GetItem", {"entityName": "zhisong_invoices", "recordId": "@triggerBody()?['text']"}, run_after)


def update_row(columns: dict, run_after: dict) -> dict:
    return connector(DATAVERSE, "UpdateOnlyRecord", {"entityName": "zhisong_invoices", "recordId": f"@{ROW_ID}",
                     **{f"item/zhisong_{k}": v for k, v in columns.items()}}, run_after)


def xero(operation: str, parameters: dict, run_after: dict | None = None) -> dict:
    action = connector(XERO, operation, parameters, run_after)
    action["inputs"]["retryPolicy"] = RETRY
    return action


def digits(expression: str) -> str:
    """ABN without spaces, dashes or an 'ABN' label, so that the duplicate check can filter on it."""
    out = f"toUpper(coalesce({expression}, ''))"
    for char in ("ABN", " ", "-", ":", "."):
        out = f"replace({out}, '{char}', '')"
    return out


def supplier_filter() -> str:
    """Xero filter: the contact with the invoice's ABN. Quotes are removed because the ABN comes from a PDF."""
    return f'TaxNumber!=null AND TaxNumber.Replace(" ","")=="@{{replace(coalesce({ROW}?[\'zhisong_suppliertaxnumber\'], \'\'), \'"\', \'\')}}"'


def pdf_path() -> str:
    return f"uriComponentToString(replace({ROW}?['zhisong_pdfurl'], {env('SiteUrl')}, ''))"


def move_pdf(folder: str, run_after: dict) -> dict:
    """Two actions: find the invoice's PDF and move it to Invoices/<folder>."""
    site = f"@{env('SiteUrl')}"
    find, move = f"Find_PDF_for_{folder}", f"Move_PDF_to_{folder}"
    return {
        find: connector(SHAREPOINT, "GetFileMetadataByPath", {"dataset": site, "path": f"@{pdf_path()}"}, run_after),
        move: connector(SHAREPOINT, "MoveFileAsync", {"dataset": site,
            "parameters/sourceFileId": f"@outputs('{find}')?['body/Id']", "parameters/destinationDataset": site,
            "parameters/destinationFolderPath": f"/Invoices/{folder}", "parameters/nameConflictBehavior": KEEP_BOTH}, after(find))}


def moved_pdf_url(folder: str) -> str:
    """The PDF's link after move_pdf, or the old link when the move failed."""
    path = f"outputs('Move_PDF_to_{folder}')?['body/Path']"
    return f"if(empty({path}), {ROW}?['zhisong_pdfurl'], concat({env('SiteUrl')}, replace(coalesce({path}, ''), ' ', '%20')))"


def html(expression: str) -> str:
    """Escape text that came from an email or a PDF before it goes into a Teams message."""
    return f"replace(replace(string(coalesce({expression}, '')), '&', '&amp;'), '<', '&lt;')"


def plain(expression: str) -> str:
    """Text for an Adaptive Card. Cards read Markdown, so square brackets from an invoice could become a link."""
    return f"replace(replace(string(coalesce({expression}, '')), '[', '('), ']', ')')"


NOT_IN_A_XERO_URL = "?%*<>"  # Xero answers 500 instead of 404 when a PO number contains one of these


def po_number_to_look_up(invoice: str) -> str:
    """The PO number, or an empty text when there is none that Xero can look up."""
    printed = f"coalesce({invoice}?['poNumber'], '')"
    return f"@if(or({', '.join(f"contains({printed}, '{char}')" for char in NOT_IN_A_XERO_URL)}), '', {printed})"


def ask_in_teams(recipient: str, card: str, thanks: str, run_after: dict, timeout: str) -> dict:
    """Post a card to one person and wait. The answer is in body/data, the person in body/responder."""
    action = connector(TEAMS, "PostCardAndWaitForResponse", {
        "poster": "Flow bot", "location": "Chat with Flow bot", "body/notificationUrl": "@listCallbackUrl()",
        "body/body/messageBody": card, "body/body/updateMessage": thanks, "body/body/recipient/to": recipient}, run_after,
        limit={"timeout": timeout})
    return {**action, "type": "OpenApiConnectionWebhook"}


def fill(node, values: dict[str, str]):
    """Replace {{name}} in a card template with the flow expression of that name."""
    if isinstance(node, dict):
        return {k: fill(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [fill(v, values) for v in node]
    if not isinstance(node, str):
        return node
    whole = re.fullmatch(r"\{\{(\w+)\}\}", node)
    if whole:
        return f"@{values[whole[1]]}"  # keeps the type: a list stays a list, true stays true
    return re.sub(r"\{\{(\w+)\}\}", lambda m: f"@{{{values[m[1]]}}}", node)


def channel_message(message: str, run_after: dict | None = None) -> dict:
    return connector(TEAMS, "PostMessageToConversation", {
        "poster": "Flow bot", "location": "Channel", "body/recipient/groupId": f"@{env('TeamId')}",
        "body/recipient/channelId": f"@{env('ChannelId')}", "body/messageBody": message}, run_after)


def invoice_name() -> str:
    return f"<b>@{{{html(ROW + "?['zhisong_invoicenumber']")}}}</b> from @{{{html(ROW + "?['zhisong_suppliername']")}}}"


def child_trigger(title: str, description: str) -> dict:
    """Manual trigger with one text input; read it with triggerBody()?['text']."""
    return {"manual": {"type": "Request", "kind": "Button", "inputs": {"schema": {"type": "object", "required": ["text"], "properties": {
        "text": {"title": title, "type": "string", "description": description,
                 "x-ms-dynamically-added": True, "x-ms-content-hint": "TEXT"}}}}}}


def respond() -> dict:
    """Answer the calling flow straight away; the steps after this keep running."""
    return {"type": "Response", "kind": "PowerApp", "runAfter": {}, "inputs": {
        "statusCode": 200, "body": {"result": "accepted"}, "schema": {"type": "object", "properties": {
            "result": {"title": "result", "type": "string", "x-ms-dynamically-added": True}}}}}


def run_child(flow_id: str, invoice_id: str, run_after: dict | None = None) -> dict:
    return {"type": "Workflow", "runAfter": run_after or {}, "inputs": {
        "host": {"workflowReferenceName": flow_id}, "body": {"text": invoice_id}}}


def clientdata(triggers: dict, actions: dict, connectors: list[str], env_vars: list[str]) -> dict:
    parameters = {"$connections": {"defaultValue": {}, "type": "Object"},
                  "$authentication": {"defaultValue": {}, "type": "SecureObject"}}
    for name in env_vars:
        v = ENV_BY_NAME[name]
        parameters[env_param(name)] = {"type": FLOW_TYPES[v.kind], "metadata": {"schemaName": v.schema_name, "description": v.description or ""}}
    refs = {api: {"runtimeSource": "embedded", "connection": {"connectionReferenceLogicalName": CONNECTORS[api][0]},
                  "api": {"name": api_name(api)}} for api in connectors}
    return {"properties": {"connectionReferences": refs, "definition": {
        "$schema": "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#",
        "contentVersion": "1.0.0.0", "parameters": parameters, "triggers": triggers, "actions": actions}},
        "schemaVersion": "1.0.0.0"}
