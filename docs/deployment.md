# Deployment

No infrastructure has been created. This page describes what production needs. **Paid Azure resources and any live
Business Central connection need written approval first.**

## Parts

| Part | Command | Notes |
| --- | --- | --- |
| Web | `frontend/Dockerfile` | Serves the interface and passes `/api` to the API, so both share one address |
| API | `backend/Dockerfile` | Health checks: `/health/live`, `/health/ready` |
| Worker | same image, `python -m app.worker` | At least two for reliability |
| PostgreSQL 16 | | Backups with point-in-time recovery |
| Document storage | | A shared private folder. An Azure Blob adapter is still to be written |

The container images were built and run together on one computer on December 28, 2026, with sample data.

## Settings

[`backend/.env.production.example`](../backend/.env.production.example) lists the names. All settings start with `IOP_` and are listed in `backend/app/core/config.py`. Required in production:

| Setting | Value |
| --- | --- |
| `IOP_ENVIRONMENT` | `production` (the default). Requires HTTPS, secure cookies and a Business Central Sandbox instead of the simulator |
| `IOP_DATABASE_URL` | From Key Vault. The login made with `grant-login` below, not the owner |
| `IOP_MALWARE_SCANNER` | Address of a ClamAV scanner, such as `clamav:3310` |
| `IOP_SECRET_KEY`, `IOP_MFA_ENCRYPTION_KEY` | From Key Vault. Create with `python -m app.cli generate-keys` |
| `IOP_ALLOWED_ORIGINS` | `["https://the-real-address"]` |
| `FORWARDED_ALLOW_IPS` | The proxy's address. Without it, everyone appears to share one address in lockouts and the log |

Outside services are off until their settings are added: see [connections.md](connections.md). Keep their keys in Key Vault.

## Two database logins

The owner's login changes the tables during a release. The application gets its own login, which can't change tables and
can only add to the activity log and order history. Create it once, without other rights:
`create role iop_app login password '...'`. Then, after **every** upgrade, run:

```bash
IOP_MIGRATION_DATABASE_URL=... python -m app.cli grant-login --login iop_app
```

## Release

1. Back up the database.
2. Run `alembic upgrade head` with an account that owns the tables (`IOP_MIGRATION_DATABASE_URL`), then `grant-login`.
3. Release the API and worker, then the web part.
4. First release only: `python -m app.cli create-admin --username NAME --name "Full Name"`, then create a second Master Admin.

Start with a new, empty database and document storage. The application refuses the simulator, sample data and a database
that holds sample records when `IOP_ENVIRONMENT` is `production`.
