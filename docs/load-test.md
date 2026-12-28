# Load test

Simulated employees use the real application, worker and database. Microsoft's services are simulated on the same
computer, so nothing reaches Azure or Business Central, and it costs nothing.

## Run it

```bash
createdb iop_load --owner iop
cd backend
export IOP_DATABASE_URL=postgresql+psycopg://iop:dev@localhost:5432/iop_load
uv run python -m loadtest.run --users 50 --pos 1000 --minutes 10 --history 250000
```

It erases that database, and refuses one whose name doesn't contain `load`. It takes about half an hour.

## What it does

| | Test | From the brief |
| --- | --- | --- |
| People at once | 50, signing in at the same moment | 20 or more |
| POs | 1,000 submitted in about 15 minutes, plus 30 sent twice | 200 to 300 a day, 500 to 1,000 later |
| Past orders | 250,000, a year at about 1,000 per working day | |
| Files | 55% PDF, 30% text, 15% scans | |
| Needs a person | 10%, answered by the simulated employees | |

Simulated faults: 1% of Business Central lookups fail, 2% of new orders are saved but the answer is lost, and no more
than 5 Business Central requests are served at once. Delays are **estimates**: 0.25 s for a lookup, 2 s to create an
order, 5 s for text recognition, 6 s for AI reading.

At the end it compares every Sales Order with its PO, line by line.

## Result, December 24, 2026

One computer with 4 processor cores and 16 GB of memory ran everything: one API process, one worker, PostgreSQL, the
simulated services and the simulated employees. **Passed on the fourth run**, after the corrections below.

| | |
| --- | --- |
| Sales Orders | 1,000 for 1,000 POs. None missing, none created twice, none with wrong contents |
| Deliberate duplicates | All 30 caught |
| Failed requests | None of 54,438. Two people were asked to try again after a simulated Business Central fault |
| Speed of the pages | Half within 0.05 s, 95% within 0.25 s, slowest 3.9 s |
| Slowest pages, 95% within | Order page 1.5 s, one-year reports 1.3 s, one-year search 1.2 s |
| Everything finished | 25 minutes after the first upload, about 40 POs a minute |
| Wait per PO | 6.7 minutes on average, 95% within 15 minutes, because 1,000 arrived almost together |

With 40 POs at the calm pace of a small run, a PO took 19 seconds on average. How fast the queue empties depends mostly
on how many requests Business Central accepts at once (this test used 4 of its 5), so a faster server would help little.

### What earlier runs showed

| Run | Found | Fixed |
| --- | --- | --- |
| 1 | The application stopped responding: requests waited for each other's database connections | Requests in progress are limited (`core/db.py`) |
| 1 | Team reports took up to 4.7 s with a year of orders | Facts stored on the order (migration `0006`) |
| 2 | Two mistakes in the test: copies of a PO had other contents than the original, and a connection was reused after it had closed | Corrected in `loadtest/` |
| 3 | A failed lookup just before creating a Sales Order caused the 9-minute safety wait meant for lost answers. One PO waited over 30 minutes | Only a lost answer to the creation itself causes it now |

Run 3 was stopped to fix this, and run 4 is the result above.

## What it can't show

- Speed and limits of the real Azure text recognition, AI model and Business Central.
- Capacity of Azure servers, database and network, and the web server in front.
- Reading accuracy. The test files are simple and made up.
- Many hours of continuous use, a server failing, or a restore from backup.

For these, repeat the test on a hosted test environment with a Business Central Sandbox. Agree on the volume with whoever
runs the Sandbox first, because it creates real Sandbox orders.
