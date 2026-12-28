# What is built

"Tested" means automated tests or a check in a browser, with simulated services. Nothing has been tested with real POs,
real Business Central or a hosted server.

| Area | State |
| --- | --- |
| Accounts: create, bulk import, three roles, temporary passwords, resets, activate, deactivate, lock, unlock, delete, restore, sessions | Built, tested |
| Sign-in: hashing, rate limits, two-step sign-in, recovery codes, sessions | Built, tested |
| Activity history, per person and overall | Built, tested |
| Manual upload, batches, priorities, one email or one per file | Built, tested |
| Reading text PDFs, Word (.docx), Excel (.xlsx), CSV, text and email (.eml) | Built, tested with simple layouts |
| Customer, item, variant and price checks, approved mappings | Built, tested with the simulator |
| Duplicate prevention | Built, tested, including parallel workers |
| Exceptions with the original document beside them, resume, retry, cancel, reassign | Built, tested |
| Search by date range on Orders, Exceptions, Activity Log, Dashboard, Performance and Reports | Built, tested |
| Dashboard, performance, profiles, reports, exports, notifications | Built, tested |
| Emergency stop, vendor categories, price tolerance, mapping approval | Built, tested |
| Azure text recognition, within the free plan's limits | Built, tested against a simulated service |
| AI reading, with invented values removed | Built, tested against a simulated service |
| Business Central Sandbox: matching, creating, reading back | Built, tested against a simulated service |
| Power Automate events | Built, tested against a simulated service |
| Malware scanning with ClamAV | Built, tested with a real scanner. Off until one is set up |
| Vendor rules for IID, USPP, XBRANDS, China and Mango | **Structure only**, no confirmed rules |

## Not built

| Missing | What happens today |
| --- | --- |
| Production Business Central | Refused. Only the simulator or a Sandbox can be used |
| Customer prices, vendor item numbers and imprint fields | Not in the standard API. See [connections.md](connections.md) |
| Older .doc and .xls files | Refused, with a hint to save as .docx or .xlsx |
| Attachments inside emails | Listed on the order, not read |
| Email intake, automatic orders from email | Not available |
| Quote matching, repeat-order rules | Earlier orders with the same customer and item are listed only |
| Confidence scores and cost reports | Not shown. Hard-to-read words lead to a question instead |
| Processing schedules, holidays, retention periods, review above an order value | Not available |
| Azure infrastructure files, monitoring dashboards | See [deployment.md](deployment.md) |
| Load test on a hosted server | Done on one computer only. See [load-test.md](load-test.md) |
