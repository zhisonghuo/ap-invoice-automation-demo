"""Deploy the flows into the AP Invoice Automation solution (create or update, then turn on).

  python flows/deploy.py            connection references + all flows
  python flows/deploy.py --off      turn the flows off

Connection IDs come from the private .env (CONN_*). The flows only hold connection references and
environment variables, so the exported solution contains no account, key or URL.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from flows import common, intake  # noqa: E402
from setup.dataverse_setup import Dataverse  # noqa: E402
from tools import envfile  # noqa: E402

FLOWS = [intake]
CLOUD_FLOW, DEFINITION = 5, 1


def quoted(value: str) -> str:
    from urllib.parse import quote
    return quote("'" + value.replace("'", "''") + "'")


def ensure_connection_references(dv: Dataverse, env: dict[str, str]) -> None:
    for api, (logical, display, key) in common.CONNECTORS.items():
        if not env.get(key):
            print(f"skipped: {display} ({key} is not set)")
            continue
        rows = dv.get_all(f"connectionreferences?$select=connectionid&$filter=connectionreferencelogicalname%20eq%20{quoted(logical.lower())}")
        body = {"connectionid": env[key]}
        if not rows:
            dv.call("POST", "connectionreferences", {**body, "connectionreferencelogicalname": logical.lower(),
                    "connectionreferencedisplayname": display, "connectorid": f"/providers/Microsoft.PowerApps/apis/{api}"}, solution=True)
            print(f"created: connection reference {display}")
        elif rows[0]["connectionid"] != env[key]:
            dv.call("PATCH", f"connectionreferences({rows[0]['connectionreferenceid']})", body, solution=True)
            print(f"updated: connection reference {display}")
        else:
            print(f"exists:  connection reference {display}")


def find_flow(dv: Dataverse, name: str) -> dict | None:
    rows = dv.get_all(f"workflows?$select=workflowid,statecode&$filter=category%20eq%20{CLOUD_FLOW}%20and%20type%20eq%20{DEFINITION}%20and%20name%20eq%20{quoted(name)}")
    return rows[0] if rows else None


def set_state(dv: Dataverse, flow_id: str, on: bool) -> None:
    dv.call("PATCH", f"workflows({flow_id})", {"statecode": 1 if on else 0, "statuscode": 2 if on else 1})


def deploy(dv: Dataverse, module) -> None:
    body = {"clientdata": json.dumps(module.build()), "description": module.DESCRIPTION}
    row = find_flow(dv, module.NAME)
    if row:
        dv.call("PATCH", f"workflows({row['workflowid']})", body, solution=True)
    else:
        dv.call("POST", "workflows", {**body, "category": CLOUD_FLOW, "type": DEFINITION, "name": module.NAME,
                                      "primaryentity": "none"}, solution=True)
        row = find_flow(dv, module.NAME)
        print(f"created: flow {module.NAME}")
    set_state(dv, row["workflowid"], True)
    print(f"on:      flow {module.NAME}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--off", action="store_true")
    args = parser.parse_args()
    env = envfile.read()
    dv = Dataverse(env["DATAVERSE_URL"], env["AZURE_CONFIG_DIR"])
    if args.off:
        for module in FLOWS:
            row = find_flow(dv, module.NAME)
            if row:
                set_state(dv, row["workflowid"], False)
                print(f"off:     flow {module.NAME}")
        return 0
    ensure_connection_references(dv, env)
    for module in FLOWS:
        deploy(dv, module)
    return 0


if __name__ == "__main__":
    sys.exit(main())
