# Accounts Payable (AP) Invoice Automation — demo

An end-to-end AP invoice pipeline on **synthetic data**: supplier invoice email → Azure AI Document Intelligence → Python rules engine (Azure Functions) → Teams approval for exceptions → Copilot Studio supplier-email agent → bill in Xero via a custom connector → Dataverse decision log.

_Work in progress. All suppliers, invoices and figures are fictional._

## Public-safety check
Run before every push: `python tools/check_public.py` (exit 0 = clean). Secrets live only in a local `.env` outside this repo (see `.env.example`).
