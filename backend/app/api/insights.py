"""Dashboard, performance, reports, notifications and saved preferences."""

import json
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select, update

from ..core.config import get_settings
from ..core.errors import invalid
from ..core.permissions import P
from ..engine.issues import KINDS
from ..engine.states import S
from ..models import Notification, Order, User
from ..services import auth, orders, profiles, reports
from .deps import DB, SignedIn, needs

router = APIRouter(tags=["Insights"])
Viewer = Annotated[User, Depends(needs(P.REPORTS_VIEW))]


def _previous(db: DB, user: User, start: datetime, end: datetime, person: UUID | None = None) -> dict | None:
    data = reports.summary(db, user, *reports.before(start, end), person)
    return data if data["submitted"] else None


@router.get("/dashboard")
def dashboard(db: DB, p: SignedIn, start: date | None = None, end: date | None = None):
    a, b = orders.period(start, end)
    return {
        "summary": reports.summary(db, p.user, a, b),
        "previous": _previous(db, p.user, a, b),
    }


def _performance(db: DB, viewer: User, a: datetime, b: datetime, person: UUID | None) -> dict:
    return {
        "summary": reports.summary(db, viewer, a, b, person),
        "previous": _previous(db, viewer, a, b, person),
        "vendors": reports.by_vendor(db, a, b, person),
        "issues": [{**r, "title": KINDS.get(r["kind"], r["kind"])} for r in reports.by_issue(db, a, b, person)],
        "weeks": reports.series(db, viewer, "week", 8, person),
        "hours": reports.hours(db, a, b, person),
    }


@router.get("/performance/mine")
def my_performance(db: DB, p: SignedIn, start: date | None = None, end: date | None = None):
    return _performance(db, p.user, *orders.period(start, end), p.user.id)


@router.get("/performance/all")
def everyone(db: DB, viewer: Viewer, start: date | None = None, end: date | None = None):
    return _performance(db, viewer, *orders.period(start, end), None)


@router.get("/performance/{user_id}")
def person_performance(db: DB, viewer: Viewer, user_id: UUID, start: date | None = None, end: date | None = None):
    return _performance(db, viewer, *orders.period(start, end), user_id)


Interval = Literal["day", "week", "month"]
Count = Annotated[int, Query(ge=1, le=63)]


@router.get("/trend")
def trend(db: DB, p: SignedIn, interval: Interval = "day", count: Count = 14):
    return reports.series(db, p.user, interval, count)


def _profile(db: DB, viewer: User, person: UUID, team: bool) -> dict:
    def results(days: int) -> dict:
        today = datetime.now(get_settings().tz).date()
        a, b = orders.period(today - timedelta(days=days - 1), today)
        return {
            "summary": reports.summary(db, viewer, a, b, person),
            "previous": _previous(db, viewer, a, b, person),
            "team": reports.team_average(db, viewer, a, b) if team else None,
        }

    return {
        "days": reports.series(db, viewer, "day", 63, person),
        "weeks": reports.series(db, viewer, "week", 8, person),
        "week": results(7),
        "month": results(30),
        "highlights": profiles.highlights(db, person),
    }


@router.get("/profile/mine")
def my_profile(db: DB, p: SignedIn):
    """A person's own results. Team averages are for managers only."""
    return _profile(db, p.user, p.user.id, team=False)


@router.get("/profile/{user_id}")
def person_profile(db: DB, viewer: Viewer, user_id: UUID):
    return _profile(db, viewer, user_id, team=True)


@router.get("/people/recent")
def people_recent(db: DB, viewer: Viewer):
    """Thirty-day results of every person, for the user cards."""
    today = datetime.now(get_settings().tz).date()
    a, b = orders.period(today - timedelta(days=29), today)
    bars = reports.recent_days(db, 10)
    return [
        {"id": r["id"], "submitted": r["submitted"], "first_pass_rate": r["first_pass_rate"], "bars": bars.get(r["id"])}
        for r in reports.by_person(db, a, b)
    ]


@router.get("/reports")
def report(db: DB, viewer: Viewer, start: date | None = None, end: date | None = None):
    a, b = orders.period(start, end)
    issues = [{**r, "title": KINDS.get(r["kind"], r["kind"])} for r in reports.by_issue(db, a, b)]
    return {
        "summary": reports.summary(db, viewer, a, b),
        "people": reports.by_person(db, a, b),
        "vendors": reports.by_vendor(db, a, b),
        "issues": issues,
        "retries": reports.retries(db, a, b),
    }


# ---- Notifications ----
@router.get("/notifications")
def notifications(db: DB, p: SignedIn):
    mine = Notification.user_id == p.user.id
    rows = db.scalars(select(Notification).where(mine).order_by(Notification.created_at.desc()).limit(100)).all()
    unread = db.scalar(select(func.count()).select_from(Notification).where(mine, Notification.read_at.is_(None)))
    to_review = orders.scope(select(func.count()).select_from(Order).where(Order.status == S.NEEDS_REVIEW), p.user)
    active = [S.SUBMITTED, S.QUEUED, S.PROCESSING, S.EXTRACTING, S.VALIDATING, S.CREATING_SO]
    running = orders.scope(select(func.count()).select_from(Order).where(Order.status.in_(active)), p.user)
    return {
        "items": [
            {
                "id": n.id,
                "kind": n.kind,
                "text": n.text,
                "order_id": n.order_id,
                "at": n.created_at,
                "read": bool(n.read_at),
            }
            for n in rows
        ],
        "unread": unread,
        "to_review": db.scalar(to_review),
        "running": db.scalar(running),
    }


class ReadIds(BaseModel):
    ids: list[UUID] | None = None  # empty means all


@router.post("/notifications/read", status_code=204)
def mark_read(body: ReadIds, db: DB, p: SignedIn):
    query = update(Notification).where(Notification.user_id == p.user.id, Notification.read_at.is_(None))
    if body.ids is not None:
        query = query.where(Notification.id.in_(body.ids))
    db.execute(query.values(read_at=auth.now()))
    db.commit()


# ---- Preferences: theme, columns and saved filters. No account data. ----
@router.put("/preferences", status_code=204)
def save_preferences(body: dict[str, Any], db: DB, p: SignedIn):
    if len(json.dumps(body)) > 20_000:
        raise invalid("Too many saved filters. Delete some first.")
    p.user.preferences = body
    db.commit()
