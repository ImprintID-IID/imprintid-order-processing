# Connections

A PO goes through Azure text recognition, an optional AI model, the checks, and Business Central. Power Automate is told
the result. Every connection is off until it is set up on the server, and all of them have only been tested against
simulated services.

```
Upload ── text recognition ── AI reading ── checks ── Business Central Sandbox ── Power Automate
          (scans, photos)     (optional)    (person)   (open Sales Order)          (alerts, SharePoint)
```

## What one real test PO needs

| Needed | From | Notes |
| --- | --- | --- |
| Tenant ID, Sandbox name and company name | Business Central admin | Never the production environment |
| An application in Microsoft Entra ID with a secret | Azure admin | Steps below |
| Item category codes for each vendor category | Orders Team | Optional. Without it, the vendor isn't checked |
| Endpoint and key of the existing Document Intelligence resource | Azure portal, Keys and Endpoint | Only for scans and photos |
| Approval, then an Azure OpenAI deployment that supports structured outputs | Project manager | Paid. Without it, fixed rules read common layouts |
| Address of a Power Automate flow | Flow owner | Optional for the first test. The HTTP trigger is a premium connector |
| A sample PO whose correct Sales Order is known | Orders Team | To compare the result |
| A computer or server that runs the application | | The README covers a test on one computer |

Put keys in `backend/.env` or Key Vault. Never in chat, email or this repository.

## Business Central Sandbox

1. In Microsoft Entra ID, register an application. Add the Dynamics 365 Business Central application permission
   `API.ReadWrite.All`, grant admin consent and create a secret.
2. In the Sandbox, open **Microsoft Entra applications**, add the client ID and set it to Enabled. Give it permission
   sets that can read customers, items, variants and sales invoices, and read and create sales orders. Not SUPER.
3. Set:

```
IOP_BUSINESS_CENTRAL_MODE=sandbox
IOP_BC_ENVIRONMENT=        # the Sandbox's name
IOP_BC_COMPANY=            # the company's name
IOP_ENTRA_TENANT_ID=
IOP_ENTRA_CLIENT_ID=
IOP_ENTRA_CLIENT_SECRET=
IOP_BC_VENDOR_BY_CATEGORY={"CATEGORY-CODE": "IID"}
```

There is no setting for production. Before the first request, the application asks Business Central for the
environment's type and stops if it isn't a Sandbox. If the type can't be read, the name must contain "sandbox".

It uses the standard [API v2.0](https://learn.microsoft.com/dynamics365/business-central/dev-itpro/api-reference/v2.0/).
That API has limits, which the company's custom API or a small extension could remove:

| Not in the standard API | What happens |
| --- | --- |
| Vendor item numbers | A person picks the item, or an approved mapping does |
| Prices agreed with a customer | Compared with the item's own price, so differences go to review |
| Imprint fields | The imprint is added as comment lines below the item. These may print on documents |
| A unique reference | The submission ID is the first comment line of the order. Don't delete it before the order is complete |

After a lost connection the application looks for the order first. Business Central may finish a request up to 8 minutes
later, so nothing is created again for 9 minutes. The new order is read back and compared line by line. If it differs, a
person checks it.

## Azure Document Intelligence

```
IOP_OCR_MODE=azure_free        # or azure_standard after an upgrade to S0
IOP_OCR_ENDPOINT=https://NAME.cognitiveservices.azure.com
IOP_OCR_KEY=
```

The free plan reads two pages per request, so longer scans are sent in parts. Scans over 10 pages, files over 4 MB
and TIFFs over 2 pages go to a person. So does everything once the month's free pages are used up. Normal PDFs, Word and
Excel files don't use it. Words that were hard to read lead to a question.

## AI reading

```
IOP_AI_MODE=azure_openai
IOP_AI_ENDPOINT=https://NAME.openai.azure.com
IOP_AI_KEY=
IOP_AI_DEPLOYMENT=             # the deployment's name
```

The model only copies values out of the document. It never sees or chooses Business Central codes. A value that isn't in
the document is removed, and printed totals are recalculated. If it can't answer, the fixed rules read the document. The
text of each PO is sent to your own Azure resource.

## Power Automate

```
IOP_POWER_AUTOMATE_URL=
IOP_POWER_AUTOMATE_SIGN_IN=entra   # or url
```

The flow starts with **When an HTTP request is received**. With `entra`, choose "Specific users in my tenant" and add the
application's service principal. With `url`, the address itself is the password, so treat it as one.

An event is sent when an order is completed, needs review, failed or was marked as a duplicate:

```json
{"event_id": "…", "event": "completed", "occurred_at": "…", "submission": "SUB-…", "file_name": "po.pdf",
 "po_number": "PO-1001", "customer_number": "…", "customer_name": "…", "vendor": "IID", "assigned_to": "…",
 "questions": [], "sales_order": "…", "sales_order_url": "…", "order_value": 153.6}
```

Events are sent again for about a day until the flow accepts them, so a flow should ignore an `event_id` it already
handled. The application creates the Sales Order itself. Orders never wait for Power Automate.

## Check them

Configuration, Connections shows each one. "Check connection" only reads, and costs nothing.
