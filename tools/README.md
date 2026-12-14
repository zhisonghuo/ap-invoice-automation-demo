# tools

| Script | What it does |
|---|---|
| `check_public.py` | Public-safety scan run before every push (tenant names, keys, tokens, private deny-list). |
| `envfile.py` | Reads/updates the private `.env` file (`%LOCALAPPDATA%\ap-invoice-demo\.env`, never committed). |
| `make_agent_eval.py` | Writes the eight evaluation cases for the supplier email agent (`test-set/agent_eval.csv`). |
| `check_agent_answers.py` | Checks an evaluation export against the agent's fixed rules; `--publish` writes `docs/evaluate-results.csv`. |
| `export_decision_log.py` | Writes `docs/decision-log-sample.csv` from the live demo, with roles instead of people. |
| `make_flow_pages.py` | Builds the interactive pages `docs/*-flow.html` (zoom, full screen) from the Markdown pages. Run it after changing one. |
| `seed_xero.py` | Creates the suppliers, items and purchase orders in the Xero Demo Company. Safe to run again. |
| `reset_demo.py` | Puts the demo back to its starting point. Shows what it would change; `--yes` does it. |
| `run_test_set.py` | Sends T1 to T8 to the shared mailbox, says which Teams button each test needs, compares the results with `test-set/expected.csv` and writes `docs/test-run-<date>.md`. |
| `demo_env.py` | Shared by the two scripts above: access to Dataverse, Xero, the library and the mailbox. |
| `xero_auth.py` | Xero OAuth 2.0 sign-in (`login`, once) and token refresh (`get_session()`, `check`). |

## End-to-end test run

```
python tools/reset_demo.py          # look first
python tools/reset_demo.py --yes
python tools/run_test_set.py
```

- The reset touches only test invoices, their files and the six demo purchase orders. Files go to the recycle bin.
- Xero answers a repeated idempotency key with the old bill, even a voided one. The documentation says for 6 minutes; here it still
  happened after more than 8. The reset therefore waits until 20 minutes after the last posting.
- The results are read 30 seconds after the last invoice: the flows save the status first and move the PDF after that.
- T4 to T8 need a person (or two) in Teams. Nothing is posted until somebody answers.

## Xero app and scopes

- App type: **Web app** (standard OAuth 2.0, authorization code flow), "just my organisation", Xero **Free** developer plan (1 connection, 1,000 calls/day).
- Redirect URI for local scripts: `http://localhost:8765/callback`. The Power Automate custom connector adds its own redirect URI.
- Scopes (granular scopes, verified on developer.xero.com, December 2026):

| Scope | Covers |
|---|---|
| `offline_access` | Refresh token (60 days, rotated on every refresh) |
| `accounting.contacts` | Contacts (suppliers) |
| `accounting.invoices` | Invoices incl. bills (`ACCPAY`) and PurchaseOrders |
| `accounting.attachments` | Attachments on bills |
| `accounting.settings` | Items, TaxRates, Organisation, Accounts |

The broad `accounting.transactions` scope is deprecated (Xero ends it in September 2027) and is not used.
