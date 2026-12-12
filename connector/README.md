# Xero custom connector

"Xero Accounting AP Demo" gives Power Automate the few Xero operations this solution needs.

| Operation | Xero call | Used for |
|---|---|---|
| GetConnections | GET /connections | Check which organisation is connected |
| GetPurchaseOrderByNumber | GET /PurchaseOrders/{number} | PO matching. An unknown number returns **404**; the flow treats that as PO_NOT_FOUND |
| GetContact | GET /Contacts/{id} | Supplier ABN (a PO does not include it) |
| GetItems | GET /Items | Reference prices |
| FindInvoices | GET /Invoices | Duplicate check in Xero |
| CreateBill | PUT /Invoices | Create the supplier bill. `Idempotency-Key` is required, so a retry cannot create a second bill |
| CreateBillAttachment | PUT /Invoices/{id}/Attachments/{file} | Attach the invoice PDF |
| UpdatePurchaseOrderStatus | POST /PurchaseOrders/{id} | Mark the PO as billed |

## Set up

1. Fill the `XeroTenantId` and `XeroClientId` environment variables (`python setup/dataverse_setup.py`).
2. Create the connector: `python setup/connector_setup.py`. It prints the redirect URL.
3. Add that redirect URL to your app on developer.xero.com.
4. In the maker portal, edit the connector, open **Security** and enter the client secret.
   The portal may show **Scope** as empty even though it is stored. Saving it empty removes the
   permissions, so enter it again first:
   `offline_access accounting.contacts accounting.invoices accounting.attachments accounting.settings`
5. Create a connection and allow access to the Xero organisation. If the app is already connected
   to it, choose **Continue with 1 organisation**.

No client ID, client secret or organisation ID is stored in these files. After changing an
environment variable, save the connector again: the values are read when the connector is saved.
