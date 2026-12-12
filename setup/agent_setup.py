"""Create or update the Copilot Studio agent that drafts supplier emails, then publish it.

  python setup/agent_setup.py            create or update from agent/instructions.md, and publish
  python setup/agent_setup.py --verify   show the agent and its publish state

The agent has instructions only: no knowledge, no tools, no topics. It gets one invoice as JSON and
answers with a subject and a body. Power Automate can only call agents of the standard type
(template default-*), not the newer Microsoft Copilot type.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from setup.dataverse_setup import Dataverse  # noqa: E402
from tools import envfile  # noqa: E402

NAME = "Supplier Query Assistant"
SCHEMA_NAME = "zhisong_SupplierQueryAssistant"
INSTRUCTIONS = ROOT / "agent" / "instructions.md"
INSTRUCTIONS_COMPONENT = 15
MICROSOFT_LOGIN, ALWAYS = 2, 1


def component_data(instructions: str) -> str:
    """The agent's instructions in the YAML form that Copilot Studio stores."""
    indented = "\n".join(f"  {line}".rstrip() for line in instructions.strip().splitlines())
    return f"kind: GptComponentMetadata\ndisplayName: {NAME}\ninstructions: |-\n{indented}\n"


def configuration() -> str:
    return json.dumps({
        "$kind": "BotConfiguration", "settings": {"GenerativeActionsEnabled": True}, "isAgentConnectable": True,
        "gPTSettings": {"$kind": "GPTSettings", "defaultSchemaName": f"{SCHEMA_NAME}.gpt.default"},
        "aISettings": {"$kind": "AISettings", "useModelKnowledge": True, "isFileAnalysisEnabled": False,
                       "isSemanticSearchEnabled": False, "optInUseLatestModels": False},
        "recognizer": {"$kind": "GenerativeAIRecognizer"}})


def find(dv: Dataverse) -> dict | None:
    rows = dv.get_all(f"bots?$select=botid,name,schemaname,publishedon,synchronizationstatus&$filter=schemaname%20eq%20'{SCHEMA_NAME}'")
    return rows[0] if rows else None


def state(bot: dict) -> dict:
    return json.loads(bot.get("synchronizationstatus") or "{}")


def wait_until(dv: Dataverse, what: str, ready, seconds: int = 300) -> dict:
    for _ in range(seconds // 10):
        bot = find(dv)
        if ready(bot):
            print(f"{what}: done")
            return bot
        time.sleep(10)
    raise SystemExit(f"{what}: not finished after {seconds} s. State: {json.dumps(state(bot))[:600]}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    env = envfile.read()
    dv = Dataverse(env["DATAVERSE_URL"], env["AZURE_CONFIG_DIR"])
    bot = find(dv)
    if not args.verify:
        if not bot:
            dv.call("POST", "bots", {
                "name": NAME, "schemaname": SCHEMA_NAME, "language": 1033, "template": "default-2.1.0", "runtimeprovider": 0,
                "authenticationmode": MICROSOFT_LOGIN, "authenticationtrigger": ALWAYS, "configuration": configuration()}, solution=True)
            bot = find(dv)
            print(f"created: agent {NAME}")
        component = {"name": NAME, "data": component_data(INSTRUCTIONS.read_text(encoding="utf-8"))}
        schema = f"{SCHEMA_NAME}.gpt.default"
        rows = dv.get_all(f"botcomponents?$select=botcomponentid&$filter=schemaname%20eq%20'{schema}'")
        if rows:
            dv.call("PATCH", f"botcomponents({rows[0]['botcomponentid']})", component, solution=True)
            print("updated: instructions")
        else:
            dv.call("POST", "botcomponents", {**component, "schemaname": schema, "componenttype": INSTRUCTIONS_COMPONENT, "language": 1033,
                                              "parentbotid@odata.bind": f"/bots({bot['botid']})"}, solution=True)
            print("created: instructions")
        if (state(bot).get("currentSynchronizationState") or {}).get("provisioningStatus") != "Provisioned":
            dv.call("POST", f"bots({bot['botid']})/Microsoft.Dynamics.CRM.PvaProvision", {})
            wait_until(dv, "provision", lambda b: (state(b).get("currentSynchronizationState") or {}).get("provisioningStatus") == "Provisioned")
        before = bot.get("publishedon")
        dv.call("POST", f"bots({bot['botid']})/Microsoft.Dynamics.CRM.PvaPublish", {})
        bot = wait_until(dv, "publish", lambda b: b.get("publishedon") and b["publishedon"] != before)
    if not bot:
        print("agent not found")
        return 1
    print(f"agent: {bot['name']} ({bot['schemaname']}), published {bot['publishedon']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
