# Playbook for the finance team

One page for the people who work with the solution. How it works inside: [business flow](business-flow.md).

## Who does what

| Role | Gets a Teams card when | Decides up to |
|---|---|---|
| **AP approver** | An invoice up to 5,000 AUD has a problem | 5,000 AUD |
| **Finance manager** | An invoice is above 5,000 AUD, or nobody answered for 48 hours | No limit |
| **AP approver**, as AP officer | An email to a supplier is ready to check | |

Clean invoices up to 5,000 AUD need nobody.

## What to do when a card arrives

1. Read **Why it needs a decision** at the top: it says what is wrong.
2. Compare the invoice with the order on the card. **Open PDF** shows the original.
3. Choose one of these. Write a short comment: it stays in the record.

| Choice | Use it when | What happens |
|---|---|---|
| **Approve** | The difference is agreed | The bill is created in Xero |
| **Correct a value**, then **Correct and check again** (or **Approve**, if that is the green button) | The invoice was misread: PO number, invoice number, ABN or date. The button is there only when a correction can help | Everything is checked again |
| **Query supplier** | The supplier must change something | AI drafts an email. You check it and press Send |
| **Reject** | The invoice is not for you, or not valid | No bill. AI drafts an email to the supplier |

## What the problems mean

| Code on the card | Meaning | Usual answer |
|---|---|---|
| `PRICE_VARIANCE` | Unit price more than 2% above the order | Approve if agreed, otherwise query |
| `LINE_NOT_ON_PO` | An item was not ordered, or its quantity or price could not be read | Approve if agreed, otherwise query |
| `QTY_OVER`, `PO_EXCEEDED` | More units, or a higher amount, than ordered | Approve if agreed, otherwise query |
| `OVER_LIMIT` | Above 5,000 AUD | Finance manager decides |
| `PO_CLOSED` | The order is already billed | Check for a second bill first |
| `PO_NOT_FOUND` | The order does not exist, or belongs to another supplier | Correct the number, or reject |
| `SUMS_MISMATCH` | Lines, subtotal, GST and total do not add up, or one is missing | Query. It cannot be approved |
| `GST_MISMATCH` | GST is not 10% of the subtotal | Query. It cannot be approved |
| `GST_NO_MISSING` | No ABN on the invoice, or not a valid one | Correct a misread ABN, otherwise query |
| `LOW_CONFIDENCE` | Hard to read, for example a poor scan | Compare every value with the PDF, then approve or correct |
| `SAME_TOTAL` | Same supplier and total within 30 days, but another number | Compare the two. A monthly fee: approve. A copy: reject |
| `DUPLICATE` | Same supplier and number: received before, or already in Xero | Nothing to do: rejected automatically, with a message in the channel |

## Reminders

| After | What happens |
|---|---|
| 24 hours without an answer | The same person gets the card again |
| 48 hours without an answer | The finance manager gets it |
| 20 more days | The channel gets a message. Nothing was posted |

## Messages in the "Invoice exceptions" channel

| Message | Do this |
|---|---|
| **Duplicate invoice rejected** | Nothing. If the supplier used an old number again by mistake, ask for the invoice with a new number |
| **No email was sent to the supplier** | After a query, the approver gets a new card by itself. After a rejection, write to the supplier yourself if needed |
| **Not posted to Xero** | Read the reason, fix the cause, ask the administrator to run it again |
| **A PDF could not be read** | It is not in the process. Open it in the shared mailbox and handle it by hand, or ask for a clear copy |
| **Invoice check failed** | Tell the administrator. The invoice was neither approved nor posted |
| **No decision yet** | Decide who handles the invoice, and tell the administrator |

## For the administrator

- **Not posted to Xero:** fix the cause, then run the flow "AP - Post to Xero" again with the ID of the invoice row. It does only the steps that are missing.
- **Invoice check failed:** run "AP - Validate invoice" again in the same way. The invoice still has the status Received.

## Limits that can be changed

An administrator changes these as settings, without changing a flow: approval limit (5,000 AUD), price tolerance (2%), duplicate window (30 days), GST rate (10%),
reading confidence (0.80), reminder (24 hours), escalation (48 hours), default payment terms (14 days), and the names of the approver and the finance manager.
