# Set up the demo

How to build the demo in your own environment, in this order. Each script explains itself in its first lines and can be run again.

This order was used for one environment, and the guide was written afterwards. It has not been followed from start to finish in a second one yet.

## What you need

- A Microsoft 365 tenant in which you are an administrator, with Teams and SharePoint, and two users: an AP approver and a finance manager
- A Power Platform environment with Dataverse and Copilot Studio. Power Automate Premium is needed for the custom connector and the HTTP steps
- An Azure subscription
- A free [Xero developer](https://developer.xero.com) app of the type **Web app**, and the Xero Demo Company (AU)
- Python 3.12 or later, PowerShell 7 and the Azure CLI
- The PowerShell modules `ExchangeOnlineManagement` and `Microsoft.Graph.Authentication`

Use a test tenant. The scripts create mailboxes, a team, Azure resources and Dataverse tables.

## Steps

Run everything from the root folder of the repository.

1. **Install and prepare the settings**

   ```
   pip install -r requirements-dev.txt
   ```

   Copy `.env.example` to `%LOCALAPPDATA%\ap-invoice-demo\.env`. This file stays outside the repository. Fill in what you know now: `DATAVERSE_URL`,
   `AZURE_CONFIG_DIR` (a folder for this Azure sign-in), `AZURE_SUBSCRIPTION_ID`, `ALERT_EMAIL`, `AP_APPROVER_EMAIL`, `XERO_CLIENT_ID`
   and `XERO_CLIENT_SECRET`. The scripts add most of the others.

2. **Sign in to Azure** with the same folder, in PowerShell:

   ```
   $env:AZURE_CONFIG_DIR = "<the folder from step 1>"
   az login
   ```

3. **Microsoft 365:** mailboxes, finance manager, team, library. Run it once for each step.

   ```
   .\setup\m365_setup.ps1 -Step Mailboxes -TenantDomain <tenant domain> -Admin <admin> -FinanceManager <user>
   ```

   Then the same with `-Step Persona`, `-Step Team`, `-Step Library` and `-Step Verify`.

4. **Azure:** Document Intelligence and the rules engine.

   ```
   .\infra\deploy.ps1 -Mode WhatIf
   .\infra\deploy.ps1 -Mode Create
   .\infra\publish_function.ps1
   ```

5. **Xero:** add the redirect URI `http://localhost:8765/callback` to your app, sign in once, and create the suppliers and orders.

   ```
   python tools/xero_auth.py login
   python tools/seed_xero.py
   ```

6. **Dataverse:** solution, tables and settings. The publisher is created if it does not exist.

   ```
   python setup/dataverse_setup.py
   ```

   With `--demo-mode`, the reminder and escalation hours are read as minutes: 24 and 48 minutes. Use it only to try the reminders.

7. **Xero connector:** `python setup/connector_setup.py`, then the steps in [connector/README.md](../connector/README.md#set-up).

8. **AI agent:** `python setup/agent_setup.py`

9. **Connections:** in the Power Automate portal, create one connection each for Outlook, SharePoint, Dataverse, Teams, Copilot Studio and the Xero connector.
   Open each connection and copy its ID from the address bar to the `CONN_...` lines in `.env`. The address of the Xero connection also contains the
   connector's internal name (it starts with `shared_`): copy it to `XERO_API_NAME`.

10. **Flows:** `python flows/deploy.py` creates the six flows and turns them on.

11. **Try it:** `python tools/run_test_set.py` sends the eight test invoices and says who has to press which button.
    See [tools/README.md](../tools/README.md#end-to-end-test-run).

## Before real invoices

This is a demo. For real use, at least these points need a decision:

- **Keys:** the keys for Document Intelligence and the rules engine are plain text settings in Dataverse. Keep them in Azure Key Vault instead.
- **Currency and credit notes:** every invoice is read as AUD, and credit notes are not supported.
- **Part deliveries:** a purchase order is marked as billed after its first invoice. A second invoice for the same order goes to a person.
- **Many bills:** from Xero, the duplicate check reads one page of 100 bills of the supplier from the last 12 months. Invoices the demo received itself are all checked.
- **Region:** choose where the data is stored and processed first.
