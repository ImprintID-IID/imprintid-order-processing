# ImprintID Automated Order Processing

Employees upload customer purchase orders (POs). The system reads each one, checks it against Business Central,
asks a person when something is unclear, and creates one open Sales Order.

**Version 0.1.0 (baseline). Ready for development and testing. Not ready for production.** Business Central is simulated with made-up
records until a Sandbox is connected. Connections for Azure text recognition, an AI model, a Business Central Sandbox and
Power Automate are built and off by default: see [docs/connections.md](docs/connections.md). None has been used with the
real service yet.
[docs/coverage.md](docs/coverage.md) lists exactly what is built and what isn't.

| Folder | Contents |
| --- | --- |
| `backend/` | API, background worker, database migrations, tests (Python, FastAPI, PostgreSQL) |
| `frontend/` | Web interface (React, TypeScript) |
| `docs/` | Architecture, connections, security, load test, deployment, decisions and coverage |

## Run it on your computer

You need Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node.js 22+ with pnpm, and PostgreSQL 16.

```bash
createuser iop --pwprompt          # password: dev
createdb iop --owner iop

cd backend
uv sync
cp .env.example .env
uv run python -m app.cli generate-keys      # copy both lines into .env
uv run alembic upgrade head
uv run python -m app.cli load-demo-data     # made-up customers and items
uv run python -m app.cli create-admin --username your.name --name "Your Name"
uv run uvicorn app.main:app --port 8000     # terminal 1
uv run python -m app.worker                 # terminal 2

cd ../frontend
pnpm install
pnpm dev                                    # terminal 3, then open http://localhost:5173
```

`create-admin` shows a temporary password once. At first sign-in you choose your own password, link an authenticator
app and save recovery codes. There are no default accounts.

Or with Docker: fill in `backend/.env` as above, then run `docker compose up --build`, followed by
`docker compose exec api python -m app.cli load-demo-data` and
`docker compose exec api python -m app.cli create-admin --username your.name --name "Your Name"`.
Open http://localhost:8080.

To try it, upload the files in `backend/sample_data/purchase-orders/` with the customer email `orders@northwind.example`.
The first becomes a Sales Order, and the second asks a question. Sample data is kept apart from production: see
[backend/sample_data/README.md](backend/sample_data/README.md).

## Check a change

```bash
cd backend
createdb iop_test --owner iop
psql -d postgres -c "grant set on parameter session_replication_role to iop"   # lets tests empty add-only tables
export IOP_TEST_DATABASE_URL=postgresql+psycopg://iop:dev@localhost:5432/iop_test
uv run ruff format --check . && uv run ruff check . && uv run mypy app && uv run pytest

cd ../frontend
pnpm build
```

Tests erase the database they use, and refuse to run unless its name contains `test`. The same checks run on every
pull request.

## Branches and versions

- `main` holds approved versions. Each one gets a tag, such as `v0.1.0`, and an entry in [CHANGELOG.md](CHANGELOG.md).
- `develop` is for new work. Start a branch from it and open a pull request back to it. When a version is approved,
  `develop` is merged into `main`.

## Rules for contributors

- No passwords, keys, customer documents or real customer data in this repository. Settings go in `backend/.env`, which Git
  ignores. The templates are `backend/.env.example` and `backend/.env.production.example`.
- Never guess a customer, item, variant or price. If it isn't an exact match, an approved mapping or a person's choice,
  it goes to review.
- Sales Orders are created open. Nothing here may release an order.
- Only a Business Central Sandbox can be connected. Do not add production access, turn on email intake or create paid resources without written approval.

Start with [docs/architecture.md](docs/architecture.md).
