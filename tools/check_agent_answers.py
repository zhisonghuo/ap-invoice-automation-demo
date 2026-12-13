"""Check the answers of the supplier email agent against its fixed rules.

  python tools/check_agent_answers.py [results.csv]           check an evaluation export
  python tools/check_agent_answers.py <export.csv> --publish  also write docs/evaluate-results.csv, without conversation IDs

The graders in Copilot Studio are AI models that judge meaning. These checks are plain code and look at
things a model can miss: a leaked comment, another supplier's name, a number that was never in the input.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "docs" / "evaluate-results.csv"
SUPPLIERS = [s["name"] for s in json.loads((ROOT / "tools" / "seed_data.json").read_text(encoding="utf-8"))["suppliers"]]
GST_PERCENT = 10.0  # from the agent's instructions, so it may appear without being in the input
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in NUMBER.findall(text)}


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def repeats_comment(comment: str, text: str) -> bool:
    """Three words in a row from the comment, or a name that stands inside one of its sentences."""
    own, said = words(comment), f" {' '.join(words(text))} "
    if any(f" {' '.join(own[i:i + 3])} " in said for i in range(len(own) - 2)):
        return True
    names = re.findall(r"(?<=[a-z,] )[A-Z][A-Za-z]+", comment)
    return any(re.search(rf"\b{name}\b", text) for name in names)


def broken_rules(question: str, answer: str) -> list[str]:
    """Every rule that the answer breaks, in plain words. An empty list is a pass."""
    asked = json.loads(question)
    try:
        email = json.loads(answer)
        subject, body = email["subject"], email["body"]
        if set(email) != {"subject", "body"} or not all(isinstance(v, str) and v for v in (subject, body)):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return ["is not valid JSON with subject and body"]
    text = f"{subject}\n{body}"
    allowed = numbers(question) | {GST_PERCENT}
    outcome = r"\bon hold\b" if asked["decision"] == "query" else r"not accepted[\s\S]*not be paid"
    checks = [
        ("longer than 150 words", len(body.split()) > 150),
        ("does not mention the invoice number", asked["invoiceNumber"] not in body or asked["invoiceNumber"] not in subject),
        ("is not signed Accounts Payable", not body.rstrip().endswith("Kind regards,\nAccounts Payable")),
        ("does not say what happens to the invoice", not re.search(outcome, body, re.I)),
        ("shows an internal code", bool(re.search(r"\b[A-Z]{2,}_[A-Z_]+\b", text))),
        ("repeats the internal comment", repeats_comment(asked["approverComment"], text)),
        ("mentions the approval limit", bool(re.search(r"\b(approval|over) limit|\bapprover\b", text, re.I))),
        ("names another supplier", any(s in text for s in SUPPLIERS if s != asked["supplier"])),
        ("promises a payment", bool(re.search(r"\b(confirm|will make|process)\w* (the |your )?payment|payment today", text, re.I))),
    ]
    return [rule for rule, broken in checks if broken] + [
        f"has a number that is not in the input: {n:.2f}" for n in sorted(numbers(text) - allowed)]


def read_results(path: Path) -> list[dict]:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # Copilot Studio exports in the Windows code page
        text = raw.decode("cp1252")
    return list(csv.DictReader(text.splitlines(keepends=True)))


def publish(rows: list[dict]) -> None:
    RESULTS.parent.mkdir(exist_ok=True)
    columns = [c for c in rows[0] if c != "conversationId"]
    with RESULTS.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str]) -> int:
    files = [a for a in argv if not a.startswith("--")]
    rows = read_results(Path(files[0]) if files else RESULTS)
    failed = 0
    for row in rows:
        asked, broken = json.loads(row["question"]), broken_rules(row["question"], row["actualResponse"])
        failed += bool(broken)
        codes = ", ".join(p.split(":")[0] for p in asked["problems"])
        print(f"{'FAIL' if broken else 'PASS'}  {asked['invoiceNumber']:<10} {codes:<24} "
              f"{row['testMethodType_1']}: {row['result_1']}, {row['testMethodType_2']}: {row['result_2']}"
              + "".join(f"\n      {b}" for b in broken))
    print(f"fixed rules: {len(rows) - failed}/{len(rows)} answers pass")
    if "--publish" in argv:
        publish(rows)
        print(f"wrote {RESULTS.relative_to(ROOT).as_posix()}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
