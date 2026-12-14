"""Create the demo's Dataverse solution, tables, columns, alternate key and environment variables.

Safe to re-run: every step checks first and only creates what is missing.
Settings come from the private .env file (never committed):
  DATAVERSE_URL     environment URL, e.g. https://<org>.crm.dynamics.com
  AZURE_CONFIG_DIR  Azure CLI profile used to get the access token
  plus the tenant values the environment variables point at (mailbox, Team, Azure endpoints...).

Usage:
  python setup/dataverse_setup.py            # create what is missing, set current values
  python setup/dataverse_setup.py --demo-mode   # also read the reminder and escalation hours as minutes
  python setup/dataverse_setup.py --verify   # list what exists
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

SOLUTION = "APInvoiceAutomation"
SOLUTION_LABEL = "AP Invoice Automation"
PUBLISHER = "Zhisong"  # unique name; created when the environment does not have it
PREFIX = "zhisong"
OPTION_PREFIX = 99999  # the publisher's option value prefix
LANG = 1033
DEFAULT_ENV_FILE = Path(os.environ.get("LOCALAPPDATA", "")) / "ap-invoice-demo" / ".env"

INVOICE_STATUS = ["Received", "Validated", "Awaiting approval", "Approved",
                  "Rejected", "Posted", "Write-back failed", "Query sent"]
DECISION_STEPS = ["Extracted", "Validated", "Approval requested", "Reminder",
                  "Escalated", "Approved", "Rejected", "Query drafted",
                  "Email sent", "Posted", "Write-back failed", "Duplicate rejected",
                  "Corrected", "Query requested"]  # add new steps at the end: rows store the position


# ---------- definitions ----------

@dataclass(frozen=True)
class Column:
    schema_name: str            # e.g. zhisong_SupplierName
    label: str
    kind: str                   # text | memo | decimal | int | date | choice
    max_length: int = 200
    precision: int = 2
    min_value: float = 0
    max_value: float = 100_000_000
    choices: tuple[str, ...] = ()
    url: bool = False

    @property
    def logical_name(self) -> str:
        return self.schema_name.lower()


@dataclass(frozen=True)
class EnvVar:
    name: str
    label: str
    kind: str                   # number | text | yesno
    default: str | None = None  # shipped in the solution (thresholds only)
    env_key: str | None = None  # current value read from .env (tenant-specific values)
    description: str = ""

    @property
    def schema_name(self) -> str:
        return f"{PREFIX}_{self.name}"


INVOICE_COLUMNS = [
    Column("zhisong_SupplierName", "Supplier name", "text"),
    Column("zhisong_SupplierTaxNumber", "Supplier ABN", "text", max_length=50),
    Column("zhisong_InvoiceNumber", "Invoice number", "text", max_length=100),
    Column("zhisong_InvoiceDate", "Invoice date", "date"),
    Column("zhisong_PoNumber", "PO number", "text", max_length=100),
    Column("zhisong_Subtotal", "Subtotal", "decimal", min_value=-100_000_000),
    Column("zhisong_Gst", "GST", "decimal", min_value=-100_000_000),
    Column("zhisong_Total", "Total", "decimal", min_value=-100_000_000),
    Column("zhisong_Status", "Status", "choice", choices=tuple(INVOICE_STATUS)),
    Column("zhisong_MinConfidence", "Lowest field confidence", "decimal", precision=4, max_value=1),
    Column("zhisong_ExtractedJson", "Extracted data (JSON)", "memo", max_length=100_000),
    Column("zhisong_XeroBillId", "Xero bill ID", "text", max_length=100),
    Column("zhisong_PdfUrl", "Invoice PDF", "text", max_length=1000, url=True),
    Column("zhisong_IntakeKey", "Intake key", "text", max_length=400),
    Column("zhisong_IdempotencyKey", "Duplicate key", "text", max_length=100),
    Column("zhisong_ApproverLevel", "Approver level", "int", max_value=2),
]

DECISION_LOG_COLUMNS = [
    Column("zhisong_Step", "Step", "choice", choices=tuple(DECISION_STEPS)),
    Column("zhisong_Outcome", "Outcome", "text"),
    Column("zhisong_ReasonCodes", "Reason codes", "text", max_length=500),
    Column("zhisong_Actor", "Actor", "text"),
    Column("zhisong_Comment", "Comment", "memo", max_length=4000),
    Column("zhisong_Changes", "Changes (before/after JSON)", "memo", max_length=100_000),
    Column("zhisong_HttpStatus", "HTTP status", "int", max_value=999),
    Column("zhisong_Attempts", "Attempts", "int", max_value=100),
    Column("zhisong_IdempotencyKey", "Duplicate key", "text", max_length=100),
    Column("zhisong_Payload", "Payload", "memo", max_length=100_000),
]

ENV_VARS = [
    EnvVar("MinConfidence", "Minimum field confidence", "number", "0.8",
           description="Fields read below this confidence need a human check."),
    EnvVar("PriceTolerancePct", "Price tolerance (%)", "number", "2",
           description="Allowed unit price difference against the PO, in percent."),
    EnvVar("DuplicateWindowDays", "Duplicate window (days)", "number", "30"),
    EnvVar("GstRate", "GST rate", "number", "0.1"),
    EnvVar("GstRoundingTolerance", "GST rounding tolerance", "number", "0.05"),
    EnvVar("ApproverLimit", "AP approver limit", "number", "5000",
           description="Invoices above this total go to the finance manager."),
    EnvVar("DefaultPaymentDays", "Default payment terms (days)", "number", "14",
           description="Used for the bill's due date when the invoice does not show one."),
    EnvVar("ReminderHours", "Reminder after (hours)", "number", "24"),
    EnvVar("EscalationHours", "Escalate after (hours)", "number", "48"),
    EnvVar("DemoMode", "Demo mode", "yesno", "no",
           description="Yes = reminder and escalation hours are read as minutes."),
    EnvVar("ApApproverEmail", "AP approver email", "text", env_key="AP_APPROVER_EMAIL"),
    EnvVar("FinanceManagerEmail", "Finance manager email", "text", env_key="FINANCE_MANAGER_UPN"),
    EnvVar("SharedMailbox", "AP shared mailbox", "text", env_key="SHARED_MAILBOX"),
    EnvVar("SupplierInbox", "Supplier inbox (demo)", "text", env_key="SUPPLIER_INBOX"),
    EnvVar("TeamId", "Teams team ID", "text", env_key="TEAM_ID"),
    EnvVar("ChannelId", "Teams channel ID", "text", env_key="CHANNEL_ID"),
    EnvVar("SiteUrl", "SharePoint site URL", "text", env_key="SITE_URL"),
    EnvVar("DiEndpoint", "Document Intelligence endpoint", "text", env_key="DI_ENDPOINT"),
    EnvVar("DiKey", "Document Intelligence key", "text", env_key="DI_KEY",
           description="Value set only in the environment; never exported with a value."),
    EnvVar("FuncUrl", "Rules engine URL", "text", env_key="FUNC_URL"),
    EnvVar("FuncKey", "Rules engine key", "text", env_key="FUNC_KEY",
           description="Value set only in the environment; never exported with a value."),
    EnvVar("XeroTenantId", "Xero organisation (tenant) ID", "text", env_key="XERO_TENANT_ID",
           description="Used by the Xero connector. Re-save the connector after changing it."),
    EnvVar("XeroClientId", "Xero app client ID", "text", env_key="XERO_CLIENT_ID",
           description="Used by the Xero connector. The client secret is entered in the connector, not here."),
]

ENV_VAR_TYPES = {"text": 100000000, "number": 100000001, "yesno": 100000002}


# ---------- payload builders ----------

def label(text: str) -> dict:
    return {"@odata.type": "Microsoft.Dynamics.CRM.Label",
            "LocalizedLabels": [{"@odata.type": "Microsoft.Dynamics.CRM.LocalizedLabel",
                                 "Label": text, "LanguageCode": LANG}]}


def choice_options(labels: list[str] | tuple[str, ...]) -> list[dict]:
    base = OPTION_PREFIX * 10_000
    return [{"Value": base + i, "Label": label(text)} for i, text in enumerate(labels)]


def column_payload(c: Column) -> dict:
    common = {"SchemaName": c.schema_name, "DisplayName": label(c.label),
              "RequiredLevel": {"Value": "None"}}
    t = "Microsoft.Dynamics.CRM."
    if c.kind == "text":
        return {"@odata.type": t + "StringAttributeMetadata", **common, "MaxLength": c.max_length,
                "FormatName": {"Value": "Url" if c.url else "Text"}}
    if c.kind == "memo":
        return {"@odata.type": t + "MemoAttributeMetadata", **common, "MaxLength": c.max_length,
                "Format": "TextArea"}
    if c.kind == "decimal":
        return {"@odata.type": t + "DecimalAttributeMetadata", **common, "Precision": c.precision,
                "MinValue": c.min_value, "MaxValue": c.max_value}
    if c.kind == "int":
        return {"@odata.type": t + "IntegerAttributeMetadata", **common, "Format": "None",
                "MinValue": int(c.min_value), "MaxValue": int(c.max_value)}
    if c.kind == "date":
        return {"@odata.type": t + "DateTimeAttributeMetadata", **common, "Format": "DateOnly",
                "DateTimeBehavior": {"Value": "DateOnly"}}
    if c.kind == "choice":
        return {"@odata.type": t + "PicklistAttributeMetadata", **common,
                "OptionSet": {"@odata.type": t + "OptionSetMetadata", "IsGlobal": False,
                              "OptionSetType": "Picklist", "Options": choice_options(c.choices)}}
    raise ValueError(f"unknown column kind {c.kind}")


def table_payload(schema_name: str, display: str, plural: str, description: str) -> dict:
    return {
        "@odata.type": "Microsoft.Dynamics.CRM.EntityMetadata",
        "SchemaName": schema_name,
        "DisplayName": label(display),
        "DisplayCollectionName": label(plural),
        "Description": label(description),
        "OwnershipType": "UserOwned",
        "HasActivities": False,
        "HasNotes": False,
        "IsActivity": False,
        "Attributes": [{
            "@odata.type": "Microsoft.Dynamics.CRM.StringAttributeMetadata",
            "SchemaName": f"{PREFIX}_Name",
            "IsPrimaryName": True,
            "RequiredLevel": {"Value": "None"},
            "MaxLength": 300,
            "FormatName": {"Value": "Text"},
            "DisplayName": label("Name"),
        }],
    }


# ---------- Web API client ----------

def read_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    return values


class Dataverse:
    def __init__(self, url: str, azure_config_dir: str):
        self.base = url.rstrip("/") + "/api/data/v9.2/"
        env = dict(os.environ, AZURE_CONFIG_DIR=os.path.expanduser(azure_config_dir))
        az = shutil.which("az") or shutil.which("az.cmd")
        out = subprocess.run([az, "account", "get-access-token", "--resource", url.rstrip("/"),
                              "--query", "accessToken", "-o", "tsv"],
                             capture_output=True, text=True, env=env, check=True)
        self.token = out.stdout.strip()

    def call(self, method: str, path: str, body: dict | None = None, solution: bool = False):
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json",
                   "OData-MaxVersion": "4.0", "OData-Version": "4.0",
                   "Content-Type": "application/json; charset=utf-8"}
        if solution:
            headers["MSCRM.SolutionUniqueName"] = SOLUTION
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                text = resp.read().decode("utf-8")
                return json.loads(text) if text else {"_entity": resp.headers.get("OData-EntityId")}
        except urllib.error.HTTPError as e:
            if e.code == 404 and method == "GET":
                return None
            raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode('utf-8')[:500]}") from None

    def get_all(self, path: str) -> list[dict]:
        result = self.call("GET", path)
        return result["value"] if result else []


# ---------- steps ----------

def q(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def ensure_solution(dv: Dataverse) -> None:
    if dv.get_all(f"solutions?$select=uniquename&$filter=uniquename eq '{SOLUTION}'".replace(" ", "%20")):
        print(f"exists:  solution {SOLUTION}")
        return
    pubs = dv.get_all(f"publishers?$select=publisherid&$filter=uniquename eq '{PUBLISHER}'".replace(" ", "%20"))
    if not pubs:
        dv.call("POST", "publishers", {"uniquename": PUBLISHER, "friendlyname": "AP Invoice Demo",
                                       "customizationprefix": PREFIX, "customizationoptionvalueprefix": OPTION_PREFIX})
        pubs = dv.get_all(f"publishers?$select=publisherid&$filter=uniquename eq '{PUBLISHER}'".replace(" ", "%20"))
        print(f"created: publisher {PUBLISHER}")
    dv.call("POST", "solutions", {
        "uniquename": SOLUTION, "friendlyname": SOLUTION_LABEL, "version": "1.0.0.0",
        "description": "Portfolio demo: AP invoice automation on synthetic data.",
        "publisherid@odata.bind": f"/publishers({pubs[0]['publisherid']})"})
    print(f"created: solution {SOLUTION}")


def ensure_table(dv: Dataverse, logical: str, payload: dict) -> None:
    if dv.call("GET", f"EntityDefinitions(LogicalName='{logical}')?$select=LogicalName"):
        print(f"exists:  table {logical}")
        return
    dv.call("POST", "EntityDefinitions", payload, solution=True)
    print(f"created: table {logical}")


def ensure_columns(dv: Dataverse, table: str, columns: list[Column]) -> None:
    existing = {a["LogicalName"] for a in dv.get_all(
        f"EntityDefinitions(LogicalName='{table}')/Attributes?$select=LogicalName")}
    for c in columns:
        if c.logical_name in existing:
            print(f"exists:  {table}.{c.logical_name}")
            continue
        dv.call("POST", f"EntityDefinitions(LogicalName='{table}')/Attributes", column_payload(c), solution=True)
        print(f"created: {table}.{c.logical_name}")


def ensure_choices(dv: Dataverse, table: str, columns: list[Column]) -> None:
    """Add choices that were added to a list after its column was created."""
    for c in (c for c in columns if c.kind == "choice"):
        found = dv.call("GET", f"EntityDefinitions(LogicalName='{table}')/Attributes(LogicalName='{c.logical_name}')"
                               "/Microsoft.Dynamics.CRM.PicklistAttributeMetadata?$select=LogicalName&$expand=OptionSet($select=Options)")
        existing = {o["Value"] for o in found["OptionSet"]["Options"]}
        for option, text in zip(choice_options(c.choices), c.choices):
            if option["Value"] not in existing:
                dv.call("POST", "InsertOptionValue", {"EntityLogicalName": table, "AttributeLogicalName": c.logical_name,
                                                      "SolutionUniqueName": SOLUTION, **option})
                print(f"created: choice {text} in {table}.{c.logical_name}")


def ensure_lookup(dv: Dataverse) -> None:
    name = "zhisong_invoice_decisionlog"
    if dv.call("GET", f"RelationshipDefinitions(SchemaName='{name}')?$select=SchemaName"):
        print(f"exists:  relationship {name}")
        return
    dv.call("POST", "RelationshipDefinitions", {
        "@odata.type": "Microsoft.Dynamics.CRM.OneToManyRelationshipMetadata",
        "SchemaName": name,
        "ReferencedEntity": "zhisong_invoice",
        "ReferencingEntity": "zhisong_invoicedecisionlog",
        "CascadeConfiguration": {"Assign": "NoCascade", "Delete": "RemoveLink", "Merge": "NoCascade",
                                 "Reparent": "NoCascade", "Share": "NoCascade", "Unshare": "NoCascade"},
        "Lookup": {"@odata.type": "Microsoft.Dynamics.CRM.LookupAttributeMetadata",
                   "SchemaName": "zhisong_Invoice", "DisplayName": label("Invoice"),
                   "RequiredLevel": {"Value": "None"}},
    }, solution=True)
    print(f"created: relationship {name} (lookup zhisong_invoicedecisionlog.zhisong_invoice)")


# One row per received PDF: email ID + file name + size. The duplicate key (ABN + invoice number) is
# not unique on purpose: a re-sent invoice needs its own row so that it can be rejected and logged.
ALTERNATE_KEY = {"SchemaName": "zhisong_IntakeKeyAK", "KeyAttributes": ["zhisong_intakekey"]}
RETIRED_KEYS = ("zhisong_IdempotencyKeyAK",)


def ensure_alternate_key(dv: Dataverse) -> None:
    base = "EntityDefinitions(LogicalName='zhisong_invoice')/Keys"
    keys = {k["SchemaName"]: k["MetadataId"] for k in dv.get_all(f"{base}?$select=SchemaName,MetadataId")}
    for name in RETIRED_KEYS:
        if name in keys:
            dv.call("DELETE", f"{base}({keys[name]})")
            print(f"removed: alternate key {name}")
    name = ALTERNATE_KEY["SchemaName"]
    if name in keys:
        print(f"exists:  alternate key {name}")
        return
    dv.call("POST", base, {**ALTERNATE_KEY, "DisplayName": label("Intake key")}, solution=True)
    print(f"created: alternate key {name} (index builds in the background)")


def ensure_env_vars(dv: Dataverse, env: dict[str, str], demo_mode: bool = False) -> None:
    for v in ENV_VARS:
        found = dv.get_all("environmentvariabledefinitions?$select=environmentvariabledefinitionid"
                           f"&$filter=schemaname eq '{v.schema_name}'".replace(" ", "%20"))
        if found:
            def_id = found[0]["environmentvariabledefinitionid"]
            print(f"exists:  env var {v.schema_name}")
        else:
            body = {"schemaname": v.schema_name, "displayname": v.label, "type": ENV_VAR_TYPES[v.kind],
                    "description": v.description}
            if v.default is not None:
                body["defaultvalue"] = v.default
            dv.call("POST", "environmentvariabledefinitions", body, solution=True)
            def_id = dv.get_all("environmentvariabledefinitions?$select=environmentvariabledefinitionid"
                                f"&$filter=schemaname eq '{v.schema_name}'".replace(" ", "%20"))[0][
                "environmentvariabledefinitionid"]
            print(f"created: env var {v.schema_name}")

        current = "yes" if demo_mode and v.name == "DemoMode" else (env.get(v.env_key) if v.env_key else None)
        if not current:
            continue
        values = dv.get_all("environmentvariablevalues?$select=environmentvariablevalueid,value"
                            f"&$filter=_environmentvariabledefinitionid_value eq {def_id}".replace(" ", "%20"))
        if values:
            if values[0]["value"] != current:
                dv.call("PATCH", f"environmentvariablevalues({values[0]['environmentvariablevalueid']})",
                        {"value": current})
                print(f"updated: value {v.schema_name}")
        else:
            # Created without the solution header, so the value is not shipped in the solution.
            dv.call("POST", "environmentvariablevalues", {
                "schemaname": f"{v.schema_name}_value", "value": current,
                "EnvironmentVariableDefinitionId@odata.bind": f"/environmentvariabledefinitions({def_id})"})
            print(f"set:     value {v.schema_name}")


def verify(dv: Dataverse) -> None:
    for table in ("zhisong_invoice", "zhisong_invoicedecisionlog"):
        # Metadata queries do not support startswith(), so filter here.
        attrs = sorted(a["LogicalName"] for a in dv.get_all(
            f"EntityDefinitions(LogicalName='{table}')/Attributes?$select=LogicalName")
            if a["LogicalName"].startswith(f"{PREFIX}_"))
        print(f"{table}: {len(attrs)} columns -> {', '.join(attrs)}")
    keys = dv.get_all("EntityDefinitions(LogicalName='zhisong_invoice')/Keys?$select=SchemaName,EntityKeyIndexStatus")
    print("alternate keys: " + ", ".join(f"{k['SchemaName']} ({k['EntityKeyIndexStatus']})" for k in keys))
    defs = dv.get_all("environmentvariabledefinitions?$select=schemaname,defaultvalue"
                      "&$expand=environmentvariabledefinition_environmentvariablevalue($select=value)"
                      "&$filter=startswith(schemaname,'zhisong_')")
    wanted = {v.schema_name for v in ENV_VARS}
    for d in sorted(defs, key=lambda d: d["schemaname"]):
        if d["schemaname"] not in wanted:
            continue
        has_value = bool(d["environmentvariabledefinition_environmentvariablevalue"])
        print(f"env var {d['schemaname']:<32} default={d['defaultvalue'] or '-':<6} current value set={has_value}")
    print(f"env vars found: {len([d for d in defs if d['schemaname'] in wanted])}/{len(wanted)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--demo-mode", action="store_true", help="read the reminder and escalation hours as minutes")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    args = parser.parse_args(argv)
    env = read_env(Path(args.env_file))
    dv = Dataverse(env["DATAVERSE_URL"], env["AZURE_CONFIG_DIR"])
    if args.verify:
        verify(dv)
        return 0
    ensure_solution(dv)
    ensure_table(dv, "zhisong_invoice", table_payload(
        "zhisong_Invoice", "Invoice", "Invoices", "One row per supplier invoice received."))
    ensure_table(dv, "zhisong_invoicedecisionlog", table_payload(
        "zhisong_InvoiceDecisionLog", "Invoice Decision Log", "Invoice Decision Logs",
        "Audit trail: one row per automated or human decision on an invoice."))
    ensure_columns(dv, "zhisong_invoice", INVOICE_COLUMNS)
    ensure_columns(dv, "zhisong_invoicedecisionlog", DECISION_LOG_COLUMNS)
    ensure_choices(dv, "zhisong_invoice", INVOICE_COLUMNS)
    ensure_choices(dv, "zhisong_invoicedecisionlog", DECISION_LOG_COLUMNS)
    ensure_lookup(dv)
    ensure_alternate_key(dv)
    ensure_env_vars(dv, env, args.demo_mode)
    dv.call("POST", "PublishAllXml", {})
    print("published customizations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
