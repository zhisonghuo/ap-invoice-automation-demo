"""Building blocks shared by the flow definitions."""
from __future__ import annotations

from setup.dataverse_setup import DECISION_STEPS, ENV_VARS, INVOICE_STATUS, OPTION_PREFIX

# connector -> (connection reference, display name, .env key holding the connection ID)
CONNECTORS = {
    "shared_office365": ("zhisong_apoutlook", "AP Invoice - Outlook", "CONN_OFFICE365"),
    "shared_sharepointonline": ("zhisong_apsharepoint", "AP Invoice - SharePoint", "CONN_SHAREPOINT"),
    "shared_commondataserviceforapps": ("zhisong_apdataverse", "AP Invoice - Dataverse", "CONN_DATAVERSE"),
    "shared_teams": ("zhisong_apteams", "AP Invoice - Teams", "CONN_TEAMS"),
}
DATAVERSE = "shared_commondataserviceforapps"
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


def connector(api: str, operation: str, parameters: dict, run_after: dict | None = None, **extra) -> dict:
    return {"type": "OpenApiConnection", "runAfter": run_after or {}, "inputs": {
        "host": {"connectionName": api, "operationId": operation, "apiId": f"/providers/Microsoft.PowerApps/apis/{api}"},
        "parameters": parameters, "authentication": "@parameters('$authentication')"}, **extra}


def log_row(step_name: str, outcome: str, *, invoice_id: str | None = None, run_after: dict | None = None, **columns) -> dict:
    """Create one decision log row. `columns` are zhisong_ column names without the prefix."""
    item = {"item/zhisong_name": f"{step_name} - {outcome}", "item/zhisong_step": step(step_name), "item/zhisong_outcome": outcome}
    item |= {f"item/zhisong_{k}": v for k, v in columns.items()}
    if invoice_id:
        item["item/zhisong_Invoice@odata.bind"] = f"/zhisong_invoices(@{{{invoice_id}}})"
    return connector(DATAVERSE, "CreateRecord", {"entityName": "zhisong_invoicedecisionlogs", **item}, run_after)


def clientdata(triggers: dict, actions: dict, connectors: list[str], env_vars: list[str]) -> dict:
    parameters = {"$connections": {"defaultValue": {}, "type": "Object"},
                  "$authentication": {"defaultValue": {}, "type": "SecureObject"}}
    for name in env_vars:
        v = ENV_BY_NAME[name]
        parameters[env_param(name)] = {"type": FLOW_TYPES[v.kind], "metadata": {"schemaName": v.schema_name, "description": v.description or ""}}
    refs = {api: {"runtimeSource": "embedded", "connection": {"connectionReferenceLogicalName": CONNECTORS[api][0]},
                  "api": {"name": api}} for api in connectors}
    return {"properties": {"connectionReferences": refs, "definition": {
        "$schema": "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#",
        "contentVersion": "1.0.0.0", "parameters": parameters, "triggers": triggers, "actions": actions}},
        "schemaVersion": "1.0.0.0"}
