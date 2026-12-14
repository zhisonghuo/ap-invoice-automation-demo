# AP Invoice Automation: the business flow

What happens to a supplier invoice from the moment it arrives, who decides what, and what nobody has to type any more.
All suppliers, invoices and people are made up. For flows, systems and security see the [technical flow](technical-flow.md).

## What it does

| Feature | What it means for the team |
|---|---|
| Reads the invoice | Supplier, number, date, purchase order, lines, GST and total are taken from the PDF. Nobody types them |
| Checks it against the purchase order | Right supplier, every item ordered, right price and quantity, sums correct, order still open |
| Stops double payments | The same invoice sent twice is rejected, even when the number is typed differently |
| Only asks when needed | A clean invoice goes straight into Xero. A problem goes to a person, with the reason |
| Decides in Teams | The card shows invoice and order together. Approve, correct, reject or ask the supplier |
| Does not forget | A reminder after 24 hours, the finance manager after 48 |
| Writes the supplier email | AI drafts it in plain words. A person checks it and presses Send |
| Creates the bill in Xero | With the PDF attached, and the purchase order marked as billed |
| Keeps the story | Who decided what, when and why, with every changed value |

## The flow

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 420}}}%%
flowchart TB

subgraph S1["1 · THE INVOICE ARRIVES"]
direction TB
  A1["👤 Supplier emails a PDF invoice<br/>to the accounts payable mailbox"]
  A2[/"📁 The PDF is saved<br/>in the invoice library"/]
  A3["🤖 AI reads the invoice<br/>supplier, number, date, order, lines, GST, total"]
  A1 --> A2 --> A3
end

subgraph S2["2 · AUTOMATIC CHECK"]
direction TB
  B1["🧮 Compared with the purchase order in Xero<br/>Seen before? Right supplier, items, price and quantity?<br/>Sums and GST correct? Within the limit? Easy to read?"]
  B2{"Result"}
  B3(["🗑 Duplicate: rejected<br/>the team gets a message"])
  B1 --> B2
  B2 -- "duplicate" --> B3
end
A3 --> B1

subgraph S3["3 · A PERSON DECIDES, IN TEAMS"]
direction TB
  C1["📋 Card with the invoice, the order and the reason<br/>up to 5,000 AUD: AP approver<br/>above 5,000 AUD: finance manager"]
  C2{"Decision"}
  C3["⏰ No answer?<br/>24 hours: reminder<br/>48 hours: finance manager"]
  C1 --> C2
  C2 -. "waiting" .-> C3
  C3 -. "new card" .-> C1
end
B2 -- "something is wrong" --> C1
C2 -- "correct a value" --> B1

subgraph S4["4 · EMAIL TO THE SUPPLIER"]
direction TB
  D1["🤖 AI drafts a short, polite email<br/>what is wrong and what we need"]
  D2["👤 AP officer checks it,<br/>changes it if needed, presses Send"]
  D3[/"✉️ The supplier gets the email"/]
  D4(["↩ A corrected invoice<br/>starts again at step 1"])
  D1 --> D2 --> D3 -.-> D4
end
C2 -- "reject, or ask the supplier" --> D1

subgraph S5["5 · INTO XERO"]
direction TB
  E1{"Last safety check<br/>supplier, sums and GST fit,<br/>bill not there yet?"}
  E2(["✅ Bill created in Xero<br/>PDF attached, order marked as billed"])
  E3["⚠️ Parked, nothing is posted<br/>the team gets a message"]
  E1 -- "yes" --> E2
  E1 -- "no" --> E3
end
B2 -- "all good" --> E1
C2 -- "approve" --> E1

subgraph S6["6 · THE RECORD"]
  F1[("🗄 Decision log<br/>every step, every decision, every changed value")]
end
E2 -.-> F1
E3 -.-> F1
D3 -.-> F1
B3 -.-> F1

classDef people fill:#dbeafe,stroke:#2563eb,color:#111827
classDef auto fill:#ede9fe,stroke:#7c3aed,color:#111827
classDef ai fill:#dcfce7,stroke:#16a34a,color:#111827
classDef rules fill:#fee2e2,stroke:#dc2626,color:#111827
classDef store fill:#fef3c7,stroke:#b45309,color:#111827
classDef email fill:#fce7f3,stroke:#db2777,color:#111827
classDef alert fill:#ffedd5,stroke:#ea580c,color:#111827
classDef done fill:#e5e7eb,stroke:#6b7280,color:#111827
classDef decision fill:#fef9c3,stroke:#a16207,color:#111827
class A1,D2 people
class C1 auto
class A3,D1 ai
class B1 rules
class A2,F1 store
class D3 email
class C3,E3 alert
class B3,D4,E2 done
class B2,C2,E1 decision
classDef stage fill:none,stroke:#8b98a5
class S1,S2,S3,S4,S5,S6 stage
```

## Who does what

| Person | Does | Does not have to |
|---|---|---|
| AP approver | Decides on invoices with a problem, up to 5,000 AUD | Look up the order: it is on the card |
| Finance manager | Decides above 5,000 AUD, and when the approver does not answer | See the clean invoices |
| AP officer | Checks the drafted supplier email and presses Send | Write it |
| Supplier | Gets a clear email and sends a corrected invoice | Call to ask what happened |

In the demo, one person is both AP approver and AP officer.

## When does a person have to decide?

| What is wrong | Example from the test set | Can it be approved as it is? |
|---|---|---|
| Price above the order by more than 2% | 173.25 an hour instead of 165.00 | Yes |
| More than was ordered | | Yes |
| An item that is not on the order | | Yes |
| Same total as another invoice, with another number | A monthly fee, or a copy | Yes |
| Total above 5,000 AUD | 7,800.00, goes to the finance manager | Yes |
| Order already billed | | Yes |
| Poor scan | A smudge over the date | Yes, after comparing the values with the PDF |
| Order number unknown, or somebody else's | PO-9999 does not exist | No: correct it, reject it or ask the supplier |
| GST is not 10% | 127.50 instead of 85.00 | No: ask the supplier for a corrected invoice, or reject it |
| The sums do not add up, or an amount is missing | | No: ask the supplier for a corrected invoice, or reject it |
| No valid ABN | | No: correct it, reject it or ask the supplier |

The limits are settings. The finance team can change them without changing a flow.

## Seen in the test run

Two clean invoices went from email to bill in about a minute with nobody involved. Three invoices with a problem were in Xero 13 to 25 seconds after the
answer in Teams. One copy was rejected, and two invoices ended with an email to the supplier instead of a bill. See the [full report](test-run-2026-12-13.md).
The run was made before three checks were added: items that are not on the order, the same total with another number, and sums that do not add up.
