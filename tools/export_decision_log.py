"""Export the decision log of the test invoices to docs/decision-log-sample.csv, with roles instead of people.

  python tools/export_decision_log.py

Reads Dataverse and changes nothing there. The export stops if an email address would be left in the file.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # run as a script
    sys.path.insert(0, str(ROOT))

from tools import demo_env  # noqa: E402

TARGET = ROOT / "docs" / "decision-log-sample.csv"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def role(match: re.Match, roles: dict[str, str]) -> str:
    found = roles.get(match[0].lower())
    if not found:
        raise SystemExit("Unknown email address in the log. Nothing was written. Add its role first.")
    return found


def readable(case: str, entry: dict, roles: dict[str, str]) -> dict:
    """One line of the export. An actor is stored as 'Name (email)', as an email, or as the name of a system."""
    if entry["step"] == "Extracted":
        actor = "Supplier (by email)"
    else:
        email = EMAIL.search(entry["actor"])
        actor = role(email, roles) if email else entry["actor"]
    changes = "; ".join(f"{c['field']}: {c['before']} -> {c['after']}" for c in json.loads(entry["changes"] or "[]"))
    line = {"case": case, "time_utc": entry["at"].replace("T", " ").rstrip("Z"), "step": entry["step"], "outcome": entry["outcome"],
            "decided_by": actor, "reason_codes": entry["codes"], "comment": EMAIL.sub(lambda m: role(m, roles), entry["comment"]), "changed_values": changes}
    if EMAIL.search(str(line)):
        raise SystemExit("An email address would be left in the export. Nothing was written.")
    return line


def main() -> int:
    demo = demo_env.Demo()
    roles = {demo.env["AP_APPROVER_EMAIL"].lower(): "AP approver", demo.env["FINANCE_MANAGER_UPN"].lower(): "Finance manager"}
    suppliers = demo.env["SUPPLIER_INBOX"].lower()
    lines = []
    for row in demo.rows():
        case = demo_env.case_of_file(demo_env.file_name(row))
        if not case:
            continue
        for r in demo.read(f"zhisong_invoicedecisionlogs?$filter=_zhisong_invoice_value eq {row['zhisong_invoiceid']}&$orderby=createdon asc"):
            entry = {"at": r["createdon"], "outcome": r["zhisong_outcome"], "actor": r["zhisong_actor"] or "", "codes": r["zhisong_reasoncodes"] or "",
                     "comment": r["zhisong_comment"] or "", "changes": r["zhisong_changes"], "step": r["zhisong_name"].split(" - ")[0]}
            # The demo's supplier addresses are name+supplier@..., all in one inbox.
            name, _, domain = suppliers.partition("@")
            for address in EMAIL.findall(entry["comment"]):
                if address.lower().split("+")[0].split("@")[0] == name.split("+")[0] and address.lower().endswith("@" + domain):
                    roles[address.lower()] = "the supplier"
            lines.append(readable(case, entry, roles))
    lines.sort(key=lambda line: (line["case"], line["time_utc"]))
    with TARGET.open("w", encoding="utf-8-sig", newline="") as f:  # the mark at the start lets Excel show all characters
        out = csv.DictWriter(f, fieldnames=list(lines[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(lines)
    print(f"wrote {TARGET.relative_to(ROOT)}: {len(lines)} lines, {len({line['case'] for line in lines})} invoices")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
