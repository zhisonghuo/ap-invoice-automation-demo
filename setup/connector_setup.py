"""Create or update the Xero custom connector in the AP Invoice Automation solution.

  python setup/connector_setup.py            create, or update the definition and policies
  python setup/connector_setup.py --verify   show the connector and its redirect URL

Uses the Dataverse Web API rather than `pac connector create`, which always names the connector
new_<title> instead of using the publisher prefix.

After an UPDATE the client secret is gone: Power Platform does not keep it when the definition changes.
Connections keep working until their token expires (30 minutes), then every call fails with 401.
So after each update: enter the secret again on the connector's Security tab, then fix the connection.
The secret is never read or written here.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from setup.dataverse_setup import Dataverse  # noqa: E402
from tools import envfile  # noqa: E402

NAME = "zhisong_XeroAccounting"
CUSTOM_CONNECTOR = 1


def pascal(policy: dict) -> dict:
    """Dataverse stores policy instances with TemplateId / Title / Parameters."""
    return {"TemplateId": policy["templateId"], "Title": policy["title"], "Parameters": policy["parameters"]}


def build_payload(api: dict, props: dict, create: bool) -> dict:
    payload = {"openapidefinition": json.dumps(api),
               "policytemplateinstances": json.dumps([pascal(p) for p in props["policyTemplateInstances"]]),
               "description": api["info"]["description"][:100]}
    if create:
        payload |= {"name": NAME, "displayname": api["info"]["title"], "connectortype": CUSTOM_CONNECTOR,
                    "iconbrandcolor": props["iconBrandColor"],
                    "connectionparameters": json.dumps(props["connectionParameters"])}
    return payload


def find(dv: Dataverse) -> dict | None:
    rows = dv.get_all(f"connectors?$filter=name%20eq%20'{NAME}'"  # Dataverse compares case-insensitively
                      "&$select=connectorid,name,displayname,connectorinternalid,connectionparameters")
    return rows[0] if rows else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    env = envfile.read()
    dv = Dataverse(env["DATAVERSE_URL"], env["AZURE_CONFIG_DIR"])
    row = find(dv)
    if not args.verify:
        api = json.loads((ROOT / "connector" / "apiDefinition.swagger.json").read_text(encoding="utf-8"))
        props = json.loads((ROOT / "connector" / "apiProperties.json").read_text(encoding="utf-8"))["properties"]
        payload = build_payload(api, props, create=row is None)
        if row:
            dv.call("PATCH", f"connectors({row['connectorid']})", payload, solution=True)
            print(f"updated: {NAME}\nNOW enter the client secret and the scopes again (connector > Security), save, and fix the connection.")
        else:
            dv.call("POST", "connectors", payload, solution=True)
            print(f"created: {NAME}")
        row = find(dv)
    if not row:
        print("connector not found")
        return 1
    oauth = json.loads(row["connectionparameters"])["token"]["oAuthSettings"]
    print(f"connector: {row['displayname']} ({row['name']})\nid: {row['connectorid']}\nredirect URL: {oauth['redirectUrl']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
