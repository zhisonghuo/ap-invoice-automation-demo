# tools

| Script | What it does |
|---|---|
| `check_public.py` | Public-safety scan run before every push (tenant names, keys, tokens, private deny-list). |
| `envfile.py` | Reads/updates the private `.env` file (`%LOCALAPPDATA%\ap-invoice-demo\.env`, never committed). |
| `make_agent_eval.py` | Writes the eight evaluation cases for the supplier email agent (`test-set/agent_eval.csv`). |
| `check_agent_answers.py` | Checks an evaluation export against the agent's fixed rules; `--publish` writes `docs/evaluate-results.csv`. |
| `xero_auth.py` | Xero OAuth 2.0 sign-in (`login`, once) and token refresh (`get_session()`, `check`). |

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
