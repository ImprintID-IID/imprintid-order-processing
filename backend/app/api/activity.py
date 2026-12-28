from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select

from ..core.permissions import P
from ..models import AuditEvent, User
from ..services.orders import EARLIEST, period
from .deps import DB, SignedIn, needs

router = APIRouter(tags=["Activity"])


def event_out(db: DB, e: AuditEvent) -> dict:
    actor = db.get(User, e.actor_id) if e.actor_id else None
    label = None
    if e.target_type == "user" and e.target_id:
        target = db.get(User, UUID(e.target_id))
        label = target.full_name if target else None
    elif e.target_type == "setting":
        label = e.target_id
    return {
        "id": e.id,
        "at": e.at,
        "actor": actor.full_name if actor else None,
        "action": e.action,
        "target_type": e.target_type,
        "target": label or e.details.get("reference"),
        "details": e.details,
        "ip": e.ip,
    }


@router.get("/activity")
def all_activity(
    db: DB,
    admin: Annotated[User, Depends(needs(P.ACTIVITY_ALL))],
    start: date | None = None,
    end: date | None = None,
    action: Annotated[str, Query(max_length=60)] = "",
    user_id: UUID | None = None,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
):
    a, b = period(start, end)
    query = select(AuditEvent).where(AuditEvent.at >= a, AuditEvent.at < b)
    if action:
        query = query.where(AuditEvent.action.startswith(action, autoescape=True))
    if user_id:
        about = (AuditEvent.target_type == "user") & (AuditEvent.target_id == str(user_id))
        query = query.where(or_(AuditEvent.actor_id == user_id, about))
    if before:
        query = query.where(AuditEvent.id < before)
    return [event_out(db, e) for e in db.scalars(query.order_by(AuditEvent.id.desc()).limit(limit))]


def person_history(
    db: DB, person: UUID, start: date | None = None, end: date | None = None, before: int | None = None, limit: int = 50
) -> list[dict]:
    """Everything the person did, and everything done to their account."""
    about = (AuditEvent.target_type == "user") & (AuditEvent.target_id == str(person))
    query = select(AuditEvent).where(or_(AuditEvent.actor_id == person, about))
    if start or end:
        a, b = period(start or EARLIEST, end)
        query = query.where(AuditEvent.at >= a, AuditEvent.at < b)
    if before:
        query = query.where(AuditEvent.id < before)
    return [event_out(db, e) for e in db.scalars(query.order_by(AuditEvent.id.desc()).limit(limit))]


Limit = Annotated[int, Query(ge=1, le=200)]


@router.get("/activity/mine")
def my_activity(
    db: DB, p: SignedIn, start: date | None = None, end: date | None = None,
    before: int | None = None, limit: Limit = 50,
):  # fmt: skip
    return person_history(db, p.user.id, start, end, before, limit)
