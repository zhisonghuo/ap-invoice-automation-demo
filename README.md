# Accounts Payable (AP) Invoice Automation

A supplier emails an invoice. This solution reads it, checks it against the purchase order, asks a person only when something is
wrong, writes the email to the supplier if one is needed, and creates the bill in Xero. Every step is in a decision log.

It is a working demo on **synthetic data**: all suppliers, invoices and people are made up, and the bills go to the Xero Demo Company (AU).

**Result of the last full run: 8 of 8 test invoices ended as expected** ([report](docs/test-run-2026-12-13.md), including what went wrong first).

## How it works

**[Business flow](docs/business-flow.md)**: what it does and who decides. **[Technical flow](docs/technical-flow.md)**: the flows, systems and security.
The short version:

```mermaid
flowchart LR
    A[Invoice email<br/>shared mailbox] --> B[PDF saved<br/>in SharePoint]
    B --> C[Fields read by<br/>Document Intelligence]
    C --> D{Rules engine<br/>Python, Azure Functions}
    D -- no problem --> G[Bill in Xero<br/>PDF attached, PO closed]
    D -- duplicate --> R[Rejected<br/>and logged]
    D -- needs a decision --> E[Approval card<br/>in Teams]
    E -- approve --> G
    E -- correct a value --> D
    E -- query or reject --> F[AI drafts the email<br/>a person sends it]
    F --> S[Supplier]
```

Every step also writes a row to the decision log in Dataverse: who or what decided, when, why, and any value that was changed.

## The rules

| Reason code | Meaning | Default |
|---|---|---|
| `DUPLICATE` | Same supplier and invoice number, or same supplier and total within 30 days, in the log or already in Xero. Rejected without asking | 30 days |
| `LOW_CONFIDENCE` | A key field was hard to read | below 0.80 |
| `PO_NOT_FOUND` / `PO_CLOSED` | The purchase order is unknown, belongs to another supplier, or is already billed | |
| `PRICE_VARIANCE` | Unit price above the purchase order | more than 2% |
| `QTY_OVER` / `PO_EXCEEDED` | More than was ordered | |
| `GST_MISMATCH` / `GST_NO_MISSING` | GST is not 10%, or there is no valid ABN | 0.05 rounding |
| `OVER_LIMIT` | Goes to the finance manager instead of the AP approver | above 5,000 AUD |

No answer: a reminder after 24 hours, the finance manager after 48. All limits are settings, not code.

## Built so that a mistake does not become a payment

- **No double bills.** The flow looks for the bill before creating it, and sends an idempotency key as a second layer.
- **In doubt, it stops.** If the supplier, the GST or the sums do not fit, the invoice is parked and the team is told. Nothing is posted.
- **Corrections are checked again.** A value changed by a person goes through the same rules.
- **The AI never sends anything.** It drafts; a person presses Send. The address comes from Xero, never from the invoice.
- **No secrets in the solution.** The export holds names of settings, not their values.

## What is in here

| Folder | Content |
|---|---|
| [`flows`](flows) | The six Power Automate flows, written in Python and deployed through the Dataverse Web API |
| [`function_app`](function_app) | The rules engine and its tests |
| [`agent`](agent) | Instructions of the Copilot Studio agent that drafts supplier emails |
| [`connector`](connector) | Custom connector for Xero: OAuth 2.0, purchase orders, bills, attachments |
| [`solution-assets/cards`](solution-assets/cards) | The Teams cards |
| [`solution`](solution) | The exported Power Platform solution, unpacked |
| [`setup`](setup), [`infra`](infra) | Scripts for Microsoft 365, Dataverse and Azure (Bicep) |
| [`tools`](tools) | Demo data, reset, end-to-end run, privacy scan |
| [`test-set`](test-set) | Eight test invoices and what should happen to each |
| [`docs`](docs), [`proof`](proof) | Business and technical flow, test report, AI evaluation, results of the live tests |

## Tests

- **255 automated tests** for the rules, flows, connector, agent answers and tools: `python -m pytest -q`
- **End-to-end run** with real emails, Teams cards and Xero bills: [report](docs/test-run-2026-12-13.md). Clean invoices took about a minute from email to bill.
- **AI emails**, eight cases: 8 of 8 have the right meaning, 8 of 8 follow the fixed rules, 7 of 8 pass the quality grader. The eighth lost its point for
  keeping an internal approval limit out of the email, which is what it is told to do ([details](proof/agent-evaluation-2026-12-13.txt)).

**Not tested yet:** a corrected invoice with the same number coming in after a query, discarding a drafted email, the AI agent or Teams being unavailable, a supplier without an email address in Xero, Xero's rate limit,
and importing the solution into a second environment.

## Run it yourself

You need a Power Platform environment with Copilot Studio, an Azure subscription and a free Xero developer app.

1. `pip install -r requirements-dev.txt`, then copy `.env.example` to `%LOCALAPPDATA%\ap-invoice-demo\.env` and fill it in.
2. Run the scripts in `setup` and `infra`. Each one explains itself in its first lines. For Xero see [connector/README.md](connector/README.md).
3. `python tools/seed_xero.py` creates the suppliers and purchase orders, and `python flows/deploy.py` the flows.
4. `python tools/run_test_set.py` sends the eight invoices and compares the results ([more](tools/README.md)).

## How it was built

Designed and reviewed by Zhisong Huo, and built together with an AI coding assistant (Claude Code). The assistant also answered the Teams cards in the test runs; the
reports say so.
