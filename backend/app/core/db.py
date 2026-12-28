import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from functools import lru_cache
from weakref import WeakKeyDictionary

import anyio
import anyio.to_thread
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

# Requests that one API process works on at once. Others wait their turn. Each holds a connection until it ends,
# so without this limit many people at once could use up all connections and block each other.
REQUESTS_AT_ONCE = 16


@lru_cache
def engine() -> Engine:
    # A second connection per request is for lookups that run beside its own transaction.
    return create_engine(
        get_settings().database_url.get_secret_value(),
        pool_size=REQUESTS_AT_ONCE, max_overflow=REQUESTS_AT_ONCE, pool_pre_ping=True,
    )  # fmt: skip


@lru_cache
def _factory() -> sessionmaker[Session]:
    return sessionmaker(engine(), expire_on_commit=False)


@contextmanager
def transaction() -> Iterator[Session]:
    """One unit of work: commits on success and rolls back on any error."""
    with _factory()() as db, db.begin():
        yield db


_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


async def get_db() -> AsyncIterator[Session]:
    """Request session. Endpoints commit themselves; anything uncommitted is rolled back."""
    # Waiting happens here, after the request was received in full, so slow senders can't take up the slots.
    async with _slots.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(REQUESTS_AT_ONCE)):
        db = _factory()()
        try:
            yield db
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(db.close)
