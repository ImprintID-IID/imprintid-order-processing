# Architecture

```
Browser ── web server (static files, /api) ── API ── PostgreSQL ── worker(s) ── Business Central (simulated or Sandbox)
                                               └── document storage ──┘
```

One code base runs as two programs: the API and the background worker. Add more of either to handle more orders.
These interfaces keep outside services replaceable, so none of them is tied to business rules:

| Interface | Available | Later |
| --- | --- | --- |
| `integrations/business_central/base.py` | Simulator, and a Sandbox through the standard API v2.0 | The company's custom API |
| `integrations/storage.py` | Local folder | Azure Blob Storage |
| `integrations/ocr.py` | Off, or Azure Document Intelligence | |
| `engine/reading.py` | Fixed rules, or a model on Azure OpenAI with every value checked against the document | Model chosen by a test on real POs |
| `integrations/power_automate.py` | Off, or events to a flow | |

## What happens to a PO

1. **Upload.** The file's type is checked by its contents. The file is saved under a random name.
2. **Submit.** One transaction creates the batch, the orders and their queue entries. Sending the same request twice
   returns the first result.
3. **Read.** A worker claims the order for a limited time. If the worker stops, another one takes over.
   Scanned pages go through text recognition first, and that result is saved before the next step.
4. **Match.** Customer, items, variants and prices are looked up in Business Central. Only an exact match, an approved
   mapping or a person's choice counts. Similar names are offered as choices, never picked.
5. **Review.** Every open question is collected at once. After the answers, all checks run again.
6. **Create.** One Sales Order is created with the submission ID as its unique reference, then read back.

Statuses and allowed moves are in `engine/states.py`. A database trigger enforces them too.

## Why there are no duplicate Sales Orders

- Duplicate checks for the same customer and PO number wait for each other (PostgreSQL advisory lock).
- Before each attempt the worker asks Business Central whether the reference already exists.
- After a lost connection nothing is created again until the first request can no longer succeed (9 minutes).
- Standard Sales Orders have no unique reference, so the Sandbox adapter keeps ours in a comment line. A small Business
  Central extension would make this a guarantee and is still recommended before production.

## Many people at once

One API process works on 16 requests at a time; more wait briefly. Each holds a database connection, so allow 32
connections per API process, plus the workers'. Customer files are read in a separate process
(`engine/isolation.py`). Results are in [load-test.md](load-test.md).

## Failures

Temporary faults are retried after 15, 60, 180, 300 and 360 seconds, continuing from the last finished step. After that
the order is marked Failed and can be retried by hand. The emergency stop in Configuration holds everything in the queue.

## Adding a vendor's rules

Each vendor has its own file in `engine/vendors/`. No vendor rules have been confirmed, so none are applied. When they
are, implement `check()` in that file and set `rules_confirmed = True`.

## Queue

The queue is a PostgreSQL table, which is enough for the planned 500+ orders a day and avoids a paid service. Azure
Service Bus can replace `engine/queue.py` if the team prefers it.
