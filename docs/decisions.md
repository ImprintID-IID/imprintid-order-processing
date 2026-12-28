# Decisions, assumptions and open questions

Updated December 24, 2026.

## Confirmed by the business

- The application is called Automated Order Processing.
- Individual usernames and passwords, created by an Admin. No public registration or shared accounts.
- Three roles: Employee (own records), Admin (everything except Master Admin accounts) and Master Admin (everything).
- An Admin gives any role except Master Admin, and can add and delete accounts except Master Admins.
- Password hashing, login rate limits, session management, multi-factor authentication and PostgreSQL.
- Passwords never in browser storage, source code or logs.
- Never invent customers, items, variants or prices. Predictions never become approved mappings by themselves.
- New Sales Orders stay open for review.
- No live Business Central connection, paid infrastructure or automatic email orders without approval.
- Source code belongs in the company's private GitHub organization.

## Assumed, easy to change

| Assumption | Where |
| --- | --- |
| 12-character passwords, 5 tries, 15-minute lock, 24-hour temporary passwords | Server settings |
| 30 idle minutes, 12 hours at most, 2 sessions per person | Server settings |
| 50 files per submission, 25 MB each | Server settings |
| Business days follow New York time | Server settings |
| Any price difference goes to review (0% tolerance) | Configuration page |
| A PO with items from several vendors goes to review | `engine/validation.py` |
| Urgent and Super Urgent only move a PO ahead in the queue | `engine/queue.py` |
| "PO-1234", "po 1234" and "1234" are the same PO number | `engine/validation.py` |
| A person's mapping suggestion applies to that customer only, after approval | `services/orders.py` |
| Against a Master Admin, an Admin can only view: no edit, reset, lock, unlock, deactivate or sign-out | `services/users.py` |
| "Delete" closes an account for good but keeps its name, orders and history. A Master Admin can restore it | `services/users.py` |
| Turning on automatic orders, once built, stays with a Master Admin | Not built yet |
| Admins and Master Admins see team averages. Employees see only their own results | `api/insights.py` |

| The application creates the Sales Order itself. Power Automate handles alerts and SharePoint | `integrations/power_automate.py` |
| Our submission ID and the imprint are comment lines on the Sales Order | `integrations/business_central/sandbox.py` |
| Quantities are in the item's base unit, and prices are the item's own | `integrations/business_central/sandbox.py` |
| A PO invoiced or ordered in the last two years under the same number is a possible duplicate | `integrations/business_central/sandbox.py` |
| Words that text recognition is less than 80% sure about are checked by a person | `integrations/ocr.py` |

## Security decisions needed

1. Who are the Master Admins? At least two are recommended, so one can help the other.
2. Can people use an authenticator app on their own phones? Security keys are the alternative and aren't built yet.
3. Are Business Central logins shared too? If so, its own history can't show who changed an order.
4. Should browsers be stopped from saving passwords? The Google profile is shared, so a saved password would be too.
5. How long should POs, activity and pictures be kept? Nothing is deleted today except unused uploads.

## Business decisions needed

1. Rules for each vendor category: minimums, imprint, charges, lead times.
2. When Urgent and Super Urgent should be used.
3. One Sales Order or several, when a PO mixes vendors.
4. The acceptable price difference.
5. Interface requirements from section 9 on.
6. A light version of the logo, if one exists. The black lettering is shown in white on navy for now.

## Approvals needed

1. A paid AI model on Azure OpenAI.
2. Azure hosting, and later the paid plan for text recognition.

## Technical information needed

1. Business Central version, sandbox access and API metadata, including custom fields.
2. Whether a small extension may be added for whole-order creation with a unique reference.
3. Sample POs with their finished Sales Orders, to test reading accuracy and choose the AI model.
