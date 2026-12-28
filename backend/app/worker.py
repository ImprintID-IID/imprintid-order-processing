"""Background worker. Run as many copies as needed: python -m app.worker"""

import logging
import signal
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from .core.config import get_settings
from .core.db import transaction
from .core.logs import configure
from .engine import pipeline, queue
from .integrations import power_automate
from .integrations.business_central.simulated import refuse_sample_data
from .integrations.storage import document_store
from .models import Document, LoginThrottle, Order
from .services import app_settings

log = logging.getLogger("iop.worker")
UNUSED_UPLOAD_HOURS = 24


def run_one() -> bool:
    """Process one job. Returns False when there is nothing to do."""
    with transaction() as db:
        if app_settings.get(db, "processing_paused"):
            return False
        lease = queue.claim(db)
    if lease is None:
        return False
    pipeline.run(lease)
    return True


def clean_up() -> None:
    """Remove files that were uploaded but never submitted, and old failure counters."""
    cutoff = datetime.now(UTC) - timedelta(hours=UNUSED_UPLOAD_HOURS)
    with transaction() as db:
        unused = ~select(Order.id).where(Order.document_id == Document.id).exists()
        old = db.scalars(
            select(Document).where(Document.created_at < cutoff, unused).with_for_update(skip_locked=True).limit(200)
        ).all()
        keys = [d.storage_key for d in old]
        for document in old:
            db.delete(document)
        db.execute(delete(LoginThrottle).where(LoginThrottle.window_started_at < cutoff))
    for key in keys:
        document_store().delete(key)


def _loop(stop: threading.Event, step: Callable[[], bool]) -> None:
    while not stop.is_set():
        try:
            if not step():
                stop.wait(1)
        except Exception:
            log.exception("worker error")
            stop.wait(5)


def main() -> None:
    configure()
    refuse_sample_data()
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    threads = [
        threading.Thread(target=_loop, args=(stop, run_one), name=f"worker-{i}")
        for i in range(get_settings().worker_concurrency)
    ]
    threads.append(threading.Thread(target=_loop, args=(stop, power_automate.send_next), name="power-automate"))
    for thread in threads:
        thread.start()
    log.info("worker started")
    while not stop.is_set():
        try:
            clean_up()
        except Exception:
            log.exception("clean-up error")
        stop.wait(3600)
    for thread in threads:  # let jobs in progress finish
        thread.join()
    log.info("worker stopped")


if __name__ == "__main__":
    main()
