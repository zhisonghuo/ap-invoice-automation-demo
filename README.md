# Accounts Payable (AP) Invoice Automation

**Supplier invoices go from the mailbox into Xero without typing. People only step in when something is wrong.**

## What it is for

In many companies, somebody opens every supplier invoice, types it into the accounting system, looks up the purchase order, and chases a manager
for an approval. It is slow, and mistakes cost money: an invoice paid twice, a price that is higher than agreed, an approval that nobody can find later.

This solution does the routine part by itself. It reads each invoice, compares it with the purchase order, and creates the bill in Xero. When something
does not fit, it asks the right person in Microsoft Teams and shows what is wrong.

**It may fit if your team**

- receives supplier invoices as PDF files by email
- works with purchase orders and checks invoices against them
- uses Microsoft 365, and Xero for the accounts
- needs approvals above a certain amount, and a record of who approved what

## Main features

| Feature | What it does for you |
|---|---|
| **Reads invoices automatically** | Supplier, invoice number, date, purchase order, lines, GST and total are taken from the PDF. Nobody types them |
| **Checks every invoice against the order** | Is every item on the order, at the agreed price and in the quantity ordered? Is it the right supplier? Do the sums and the GST fit? Is the order still open? |
| **Stops duplicates** | An invoice that was sent twice is rejected, even when the number is written differently. Same total but another number: a person is asked |
| **Sends clean invoices straight through** | If everything fits, the bill is created in Xero with the PDF attached. Nobody has to touch it |
| **Asks for approval in Teams** | The approver sees the invoice, the order and the problem on one card, and can approve, correct, reject or ask the supplier |
| **Respects your limits** | Invoices above 5,000 AUD go to the finance manager. You choose the limit |
| **Reminds and escalates** | No answer after 24 hours: a reminder. After 48 hours: the finance manager is asked |
| **Writes the email to the supplier** | AI drafts a polite message that explains the problem. A person checks it and presses Send |
| **Keeps a full record** | Who decided what, when and why, and every value that was changed. Useful for questions and audits |

## Three examples

| What arrives | What happens |
|---|---|
| **A correct invoice** | The bill is in Xero about a minute after the email. Nobody does anything |
| **The hourly rate is 173.25, but 165.00 was agreed** | The approver gets a card in Teams that shows both prices. After "Approve", the bill is in Xero in 13 seconds |
| **The GST on the invoice is wrong** | No bill is created. AI drafts an email that asks the supplier for a corrected invoice, and a person sends it |

These times are from the [test run](docs/test-run-2026-12-13.md), where all 8 test invoices ended as expected. The report also shows what went wrong first.

## How it works

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 300}}}%%
flowchart LR
    A["Invoice email"] --> C["AI reads<br/>the PDF"]
    C --> D{"Rules<br/>check"}
    D -- "all good" --> G["Bill in Xero<br/>with the PDF"]
    D -- "duplicate" --> R["Rejected<br/>and logged"]
    D -- "problem" --> E["A person decides<br/>in Teams"]
    E -- "approve" --> G
    E -- "query or reject" --> F["AI drafts an email,<br/>a person sends it"]
classDef auto fill:#ede9fe,stroke:#7c3aed,color:#111827
classDef ai fill:#dcfce7,stroke:#16a34a,color:#111827
classDef rules fill:#fee2e2,stroke:#dc2626,color:#111827
classDef ext fill:#cffafe,stroke:#0891b2,color:#111827
classDef done fill:#e5e7eb,stroke:#6b7280,color:#111827
%% empty corner for the zoom buttons on GitHub
F ~~~ Z["zoom buttons"]
classDef space fill:none,stroke:none,color:transparent
class Z space
class A,E auto
class C,F ai
class D rules
class G ext
class R done
```

More detail, with who decides what: **[Business flow](docs/business-flow.md)**. For the people who use it every day: **[Playbook](docs/playbook.md)**.
A record of all eight test invoices: **[Decision log](docs/decision-log-sample.csv)**.

## Built so that a mistake does not become a payment

- **No double bills.** It looks in Xero first. If the bill is already there, it does not create a second one.
- **In doubt, it stops.** If the supplier, the GST or the sums do not fit, nothing goes into Xero and the team gets a message.
- **Corrections are checked again.** A value changed by a person goes through the same rules.
- **The AI never sends anything.** It drafts; a person presses Send. The address comes from Xero, never from the invoice.
- **Passwords and keys stay private.** They are kept in your own environment, not in the files of this project.

## What can be changed

- **Settings, without changing a flow:** approval limit, price tolerance, GST rate, reminder times, who approves.
- **With some development:** more approval levels, other checks, other documents, or another accounting system in place of Xero. The checks are separate
  from the connection to Xero, so they can stay.

## About this demo

This is a working demo on **synthetic data**. All suppliers, invoices and people are made up, and the bills go to the Xero Demo Company (AU).
It is not a finished product: the last part of [Tests](#tests) lists what has not been tested yet.

---

## For technical readers

Power Automate, Copilot Studio, Dataverse, Teams, SharePoint, Azure AI Document Intelligence, Azure Functions (Python) and a custom connector for the Xero API.
Flows, systems, error handling and security: **[Technical flow](docs/technical-flow.md)**.

### The rules

| Reason code | Meaning | Default |
|---|---|---|
| `DUPLICATE` | Same supplier and invoice number, in the log or already in Xero. Rejected without asking | |
| `SAME_TOTAL` | Same supplier and total, another number. Can be a copy or the next monthly fee, so a person is asked | within 30 days |
| `LOW_CONFIDENCE` | A key field was hard to read, or is empty | below 0.80 |
| `PO_NOT_FOUND` / `PO_CLOSED` | The purchase order is unknown, belongs to another supplier, or is already billed | |
| `LINE_NOT_ON_PO` | An invoice line is not on the purchase order, or has no quantity or price | |
| `PRICE_VARIANCE` | Unit price above the purchase order | more than 2% |
| `QTY_OVER` / `PO_EXCEEDED` | More than was ordered. Lines with the same item are added up | |
| `SUMS_MISMATCH` | Lines, subtotal, GST and total do not fit together, or one is missing | 0.02 rounding |
| `GST_MISMATCH` / `GST_NO_MISSING` | GST is not 10%, or there is no valid ABN | 0.05 rounding |
| `OVER_LIMIT` | Goes to the finance manager instead of the AP approver | above 5,000 AUD |

No answer: a reminder after 24 hours, the finance manager after 48. All limits are settings, not code.

### What is in here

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

### Tests

- **302 automated tests** for the rules, flows, connector, agent answers and tools: `python -m pytest -q`
- **End-to-end run** with real emails, Teams cards and Xero bills: [report](docs/test-run-2026-12-13.md). Clean invoices took about a minute from email to bill.
  The run is from 13 December 2026, before the checks `LINE_NOT_ON_PO`, `SAME_TOTAL` and `SUMS_MISMATCH` were added. Those were tried with two extra live
  invoices; the full run has not been repeated with them yet.
- **AI emails**, eight cases: 8 of 8 have the right meaning, 8 of 8 follow the fixed rules, 7 of 8 pass the quality grader. The eighth lost its point for
  keeping an internal approval limit out of the email, which is what it is told to do ([details](proof/agent-evaluation-2026-12-13.txt)). This was before three problems were added
  (`LINE_NOT_ON_PO`, `SAME_TOTAL`, `SUMS_MISMATCH`); for those, two live emails were read by hand.

**Not tested yet:** a corrected invoice with the same number coming in after a query, discarding a drafted email, the AI agent or Teams being unavailable, a supplier without an email address in Xero, Xero's rate limit,
and importing the solution into a second environment.

### Run it yourself

**Only the rules and the tests:** Python 3.12 or later, no accounts needed.

```
pip install -r requirements-dev.txt
python -m pytest -q
```

**The whole demo:** you need a Microsoft 365 test tenant, a Power Platform environment with Copilot Studio, an Azure subscription and a free Xero developer app.
The [setup guide](docs/setup.md) has every step in order, and what to decide before real use.

### How it was built

Designed and reviewed by Zhisong Huo, and built together with an AI coding assistant (Claude Code). The assistant also answered the Teams cards in the test runs; the
reports say so.
