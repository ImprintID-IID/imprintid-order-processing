"""Setup commands, run on the server by someone with access to it.

python -m app.cli generate-keys
python -m app.cli create-admin --username first.last --name "First Last"
python -m app.cli recover-admin --username first.last
python -m app.cli load-demo-data
python -m app.cli grant-login --login iop_app
"""

import argparse
import base64
import os
import re
import secrets
import sys

from sqlalchemy import create_engine, select, text

from .core import audit
from .core.audit import Origin
from .core.config import get_settings
from .core.db import transaction
from .core.permissions import MASTER_ADMIN
from .models import User
from .services import auth, users

SERVER = Origin(ip="server", user_agent="command line")


def generate_keys() -> None:
    print(f"IOP_SECRET_KEY={secrets.token_urlsafe(48)}")
    print(f"IOP_MFA_ENCRYPTION_KEY={base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}")


def create_admin(username: str, name: str) -> None:
    """The first Master Admin. Refused once one exists; later ones are made in the application."""
    with transaction() as db:
        if users.active_admins(db):
            sys.exit("A Master Admin already exists. Create more in User Management.")
        values, errors = users._clean({"username": username, "full_name": name, "role": MASTER_ADMIN})
        if errors:
            sys.exit(" ".join(errors.values()))
        user = User(**values)
        db.add(user)
        db.flush()
        temporary = auth.set_temporary_password(db, user)
        audit.record(db, "user.created", target=("user", user.id), origin=SERVER, role=user.role, via="setup")
    _show(user.username, temporary)


def recover_admin(username: str) -> None:
    """For when no Master Admin can sign in. Resets one admin's password and authenticator."""
    with transaction() as db:
        user = db.scalar(select(User).where(User.username == username.lower(), User.role == MASTER_ADMIN))
        if user is None:
            sys.exit("No Master Admin has this username.")
        if user.status == "deleted":
            sys.exit("This account was deleted. Another Master Admin can restore it.")
        user.status = "active" if user.last_login_at else "pending"
        user.locked_by_admin_at = None
        temporary = auth.set_temporary_password(db, user)
        auth.remove_mfa(db, user)
        auth.clear_lock(db, user)
        auth.end_sessions(db, user.id, "recovery", actor=None, origin=SERVER)
        audit.record(db, "user.recovered_on_server", target=("user", user.id), origin=SERVER)
    _show(username, temporary)


def _show(username: str, temporary: str) -> None:
    print(f"Username: {username}\nTemporary password: {temporary}\nIt is shown once and expires in 24 hours.")


def load_demo_data() -> None:
    if get_settings().environment == "production":
        sys.exit("Sample data can't be loaded in production.")
    from .integrations.business_central.simulated import seed

    with transaction() as db:
        seed(db)
    print("Made-up customers and items were added to the Business Central simulator.")


def grant_login(login: str) -> None:
    """Let a separate database login run the application without owning the tables.

    It can't change tables or remove the triggers that protect the history, even if the application
    is broken into. Run it as the owner (IOP_MIGRATION_DATABASE_URL) after every upgrade.
    """
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,40}", login):
        sys.exit("Use a login name of small letters, numbers and underscores.")
    owner = os.environ.get("IOP_MIGRATION_DATABASE_URL")
    if not owner:
        sys.exit("Set IOP_MIGRATION_DATABASE_URL to the login that owns the tables.")
    with create_engine(owner).begin() as db:
        owned = db.scalar(text("select exists(select from pg_tables where tableowner = :n)"), {"n": login})
        if owned or db.scalar(text("select rolsuper from pg_roles where rolname = :n"), {"n": login}) is not False:
            sys.exit("This login doesn't exist, owns tables or is a superuser. Create a new one without rights.")
        for schema in ("public", "bc_simulator"):
            db.execute(text(f"grant usage on schema {schema} to {login}"))
            db.execute(text(f"grant select, insert, update, delete on all tables in schema {schema} to {login}"))
            db.execute(text(f"grant usage on all sequences in schema {schema} to {login}"))
        for table in ("audit_events", "order_events", "order_notes"):
            db.execute(text(f"revoke update, delete, truncate on {table} from {login}"))
        db.execute(text(f"revoke insert, update, delete on alembic_version from {login}"))
    print(f"{login} can now run the application.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("generate-keys")
    commands.add_parser("load-demo-data")
    new = commands.add_parser("create-admin")
    new.add_argument("--username", required=True)
    new.add_argument("--name", required=True)
    commands.add_parser("recover-admin").add_argument("--username", required=True)
    commands.add_parser("grant-login").add_argument("--login", required=True)
    args = parser.parse_args()
    if args.command == "generate-keys":
        generate_keys()
    elif args.command == "load-demo-data":
        load_demo_data()
    elif args.command == "grant-login":
        grant_login(args.login)
    elif args.command == "create-admin":
        create_admin(args.username, args.name)
    else:
        recover_admin(args.username)


if __name__ == "__main__":
    main()
