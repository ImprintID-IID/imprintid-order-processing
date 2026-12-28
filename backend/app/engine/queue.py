"""The processing queue, kept in PostgreSQL.

A job is written in the same transaction as its order, so neither can exist without the other.
Azure Service Bus can replace this module; callers only use these four functions.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from ..core.config import get_settings
from ..models import Job, Order


@dataclass(frozen=True)
class Lease:
    order_id: uuid.UUID
    token: uuid.UUID
    recovered: bool  # an earlier worker stopped before finishing


class LeaseLost(Exception):
    """Another worker owns this job now, or it was withdrawn. Stop without changing anything."""


def put(db: Session, order: Order, delay_seconds: float = 0) -> None:
    at = datetime.now(UTC)
    values = {
        "priority": order.priority,
        "owner_id": order.owner_id,
        "queued_at": at,
        "run_after": at + timedelta(seconds=delay_seconds),
        "lease_token": None,
        "lease_until": None,
    }
    db.execute(
        insert(Job)
        .values(order_id=order.id, **values)
        .on_conflict_do_update(index_elements=[Job.order_id], set_=values)
    )


def claim(db: Session) -> Lease | None:
    """Take the next job: urgent first, then whoever has the fewest running, then oldest."""
    at, running = datetime.now(UTC), aliased(Job)
    busy = (
        select(func.count())
        .select_from(running)
        .where(running.owner_id == Job.owner_id, running.lease_until > at)
        .scalar_subquery()
    )
    job = db.scalar(
        select(Job)
        .where(Job.run_after <= at, or_(Job.lease_until.is_(None), Job.lease_until < at))
        .order_by(Job.priority.desc(), busy, Job.queued_at)
        .limit(1)
        .with_for_update(skip_locked=True, of=Job)
    )
    if job is None:
        return None
    lease = Lease(job.order_id, uuid.uuid4(), recovered=job.lease_until is not None)
    job.lease_token = lease.token
    job.lease_until = at + timedelta(seconds=get_settings().job_lease_seconds)
    return lease


def hold(db: Session, lease: Lease) -> None:
    """Check that this worker still owns the job, and extend its time."""
    until = datetime.now(UTC) + timedelta(seconds=get_settings().job_lease_seconds)
    found = db.execute(
        update(Job)
        .where(Job.order_id == lease.order_id, Job.lease_token == lease.token)
        .values(lease_until=until)
        .returning(Job.order_id)
    ).first()
    if not found:
        raise LeaseLost


def remove(db: Session, order_id: uuid.UUID) -> None:
    if job := db.get(Job, order_id):
        db.delete(job)
        db.flush()
