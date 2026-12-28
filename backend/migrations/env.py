"""Uses IOP_MIGRATION_DATABASE_URL when set, so the application's own login needs no rights to change tables."""

import os

from alembic import context
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.models import Base


def run() -> None:
    url = os.environ.get("IOP_MIGRATION_DATABASE_URL") or get_settings().database_url.get_secret_value()
    with create_engine(url).connect() as connection:
        connection.execute(text("create schema if not exists bc_simulator"))
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            include_schemas=True,
            include_name=lambda name, kind, _: kind != "schema" or name in (None, "bc_simulator"),
        )
        with context.begin_transaction():
            context.run_migrations()


run()
