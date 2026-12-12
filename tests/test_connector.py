"""The Xero custom connector definition (connector/*.json)."""
import json
from pathlib import Path

from setup import dataverse_setup as ds
from tools import xero_auth

CONN = Path(__file__).resolve().parent.parent / "connector"
API = json.loads((CONN / "apiDefinition.swagger.json").read_text(encoding="utf-8"))
PROPS = json.loads((CONN / "apiProperties.json").read_text(encoding="utf-8"))["properties"]
OPS = {op["operationId"]: (method, path, op) for path, ms in API["paths"].items() for method, op in ms.items()}
OAUTH = PROPS["connectionParameters"]["token"]["oAuthSettings"]


def params(op_id):
    return {p["name"]: p for p in OPS[op_id][2].get("parameters", [])}


def test_operations_are_exactly_the_planned_ones():
    assert {k: v[:2] for k, v in OPS.items()} == {
        "GetConnections": ("get", "/connections"),
        "GetPurchaseOrderByNumber": ("get", "/api.xro/2.0/PurchaseOrders/{PurchaseOrder}"),
        "GetContact": ("get", "/api.xro/2.0/Contacts/{ContactID}"),
        "FindContacts": ("get", "/api.xro/2.0/Contacts"),
        "GetItems": ("get", "/api.xro/2.0/Items"),
        "FindInvoices": ("get", "/api.xro/2.0/Invoices"),
        "CreateBill": ("put", "/api.xro/2.0/Invoices"),
        "CreateBillAttachment": ("put", "/api.xro/2.0/Invoices/{InvoiceID}/Attachments/{FileName}"),
        "UpdatePurchaseOrderStatus": ("post", "/api.xro/2.0/PurchaseOrders/{PurchaseOrder}"),
    }


def test_no_two_paths_differ_only_by_parameter_name():
    import re
    shapes = [re.sub(r"\{[^}]+\}", "{}", p) for p in API["paths"]]
    assert len(shapes) == len(set(shapes))


def test_create_bill_requires_idempotency_key():
    key = params("CreateBill")["Idempotency-Key"]
    assert (key["in"], key["required"], key["maxLength"]) == ("header", True, 128)


def test_create_bill_can_only_create_supplier_bills():
    bill = API["definitions"]["BillRequest"]["properties"]["Invoices"]["items"]["properties"]
    assert (bill["Type"]["default"], bill["Type"]["enum"], bill["Type"]["x-ms-visibility"]) == ("ACCPAY", ["ACCPAY"], "internal")


def test_path_parameters_are_declared_required_and_url_encoded():
    for op_id, (_, path, _op) in OPS.items():
        for name in [s[1:-1] for s in path.split("/") if s.startswith("{")]:
            p = params(op_id)[name]
            assert (p["in"], p["required"], p["x-ms-url-encoding"]) == ("path", True, "single"), op_id


def test_tenant_header_comes_from_environment_variable():
    policy = next(p for p in PROPS["policyTemplateInstances"] if p["parameters"]["x-ms-apimTemplateParameter.name"] == "xero-tenant-id")
    assert policy["templateId"] == "setheader"
    assert policy["parameters"]["x-ms-apimTemplateParameter.value"] == '@environmentVariables("zhisong_XeroTenantId")'
    assert set(policy["parameters"]["x-ms-apimTemplate-operationName"]) == set(OPS) - {"GetConnections"}


def test_oauth_matches_the_granted_scopes_and_endpoints():
    assert " ".join(OAUTH["scopes"]) == xero_auth.SCOPES
    custom = OAUTH["customParameters"]
    assert custom["authorizationUrl"]["value"] == xero_auth.AUTHORIZE_URL
    assert custom["tokenUrl"]["value"] == custom["refreshUrl"]["value"] == xero_auth.TOKEN_URL
    assert OAUTH["redirectMode"] == "GlobalPerConnector"


def test_no_credentials_in_the_files():
    assert OAUTH["clientId"] == '@environmentVariables("zhisong_XeroClientId")'
    assert "clientSecret" not in json.dumps(PROPS)


def test_environment_variables_exist_in_the_solution_setup():
    by_name = {v.name: v for v in ds.ENV_VARS}
    assert by_name["XeroTenantId"].env_key == "XERO_TENANT_ID"
    assert by_name["XeroClientId"].env_key == "XERO_CLIENT_ID"


def test_update_payload_leaves_security_settings_alone():
    from setup import connector_setup as cs
    assert "connectionparameters" not in cs.build_payload(API, PROPS, create=False)
    created = cs.build_payload(API, PROPS, create=True)
    assert created["name"].startswith("zhisong_") and "connectionparameters" in created
