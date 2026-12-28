"""Numbers for the dashboard, performance and reports pages."""

from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Integer, case, cast, extract, func, select, text
from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..engine.states import RUNNING, WAITING, S
from ..models import Order, OrderEvent, OrderIssue, User
from .orders import scope


def _count(condition) -> Any:
    return func.count(case((condition, 1)))


def _measures() -> list[Any]:
    done, first = (
        Order.status == S.COMPLETED,
        (Order.status == S.COMPLETED) & (Order.retried == 0) & ~Order.reviewed,
    )
    return [
        func.count(Order.id).label("submitted"),
        _count(done).label("completed"),
        _count(Order.status.in_(RUNNING)).label("processing"),
        _count(Order.status.in_(WAITING)).label("queued"),
        _count(Order.status == S.NEEDS_REVIEW).label("needs_review"),
        _count(Order.status == S.FAILED).label("failed"),
        _count(Order.status == S.DUPLICATE).label("duplicates"),
        _count(Order.status == S.CANCELLED).label("cancelled"),
        _count(first).label("first_pass"),
        func.coalesce(func.sum(case((done, Order.order_value))), 0).label("value"),
        func.avg(case((done, Order.processing_ms))).label("average_ms"),
        func.coalesce(func.sum(Order.pages), 0).label("pages"),
    ]


def _shape(row: Any) -> dict[str, Any]:
    data = dict(row._mapping)
    judged = data["completed"] + data["needs_review"] + data["failed"]
    data["first_pass_rate"] = data["first_pass"] / judged if judged else None
    data["value"] = float(data["value"])
    data["average_ms"] = int(data["average_ms"]) if data["average_ms"] is not None else None
    return data


def _within(query, start: datetime, end: datetime):
    return query.where(Order.created_at >= start, Order.created_at < end)


def _resolved(db: Session, start: datetime, end: datetime) -> dict[UUID, int]:
    """Orders each person corrected or closed in review."""
    rows = db.execute(
        select(OrderEvent.actor_id, func.count())
        .where(
            OrderEvent.from_status == S.NEEDS_REVIEW,
            OrderEvent.actor_id.is_not(None),
            OrderEvent.at >= start,
            OrderEvent.at < end,
        )
        .group_by(OrderEvent.actor_id)
    )
    return {k: n for k, n in rows if k}


def summary(db: Session, user: User, start: datetime, end: datetime, person: UUID | None = None) -> dict[str, Any]:
    query = _within(scope(select(*_measures()), user), start, end)
    if person:
        query = query.where(Order.submitted_by == person)
    data = _shape(db.execute(query).one())
    resolved = _resolved(db, start, end)
    data["resolved"] = resolved.get(person, 0) if person else sum(resolved.values())
    return data


def _slots(interval: str, count: int) -> list[date]:
    """First day of each of the last `count` days, weeks or months, in the business time zone."""
    today = datetime.now(get_settings().tz).date()
    if interval == "month":
        months = today.year * 12 + today.month - 1
        return [date((m := months - i) // 12, m % 12 + 1, 1) for i in range(count - 1, -1, -1)]
    first, step = (today, 1) if interval == "day" else (today - timedelta(days=today.weekday()), 7)
    return [first - timedelta(days=step * i) for i in range(count - 1, -1, -1)]


def series(db: Session, user: User, interval: str, count: int, person: UUID | None = None) -> list[dict[str, Any]]:
    """Results for each recent day, week or month, including empty ones."""
    slots, zone = _slots(interval, count), get_settings().business_timezone
    start = datetime.combine(slots[0], time.min, get_settings().tz)
    # The slot is a local date, computed once so that every query groups by the same expression.
    slot = func.date(func.timezone(zone, func.date_trunc(interval, Order.created_at, zone))).label("slot")
    query = scope(select(slot, *_measures()), user).where(Order.created_at >= start)
    if person:
        query = query.where(Order.submitted_by == person)
    found = {r.slot: _shape(r) for r in db.execute(query.group_by(text("slot")))}
    reviewed = func.date(func.timezone(zone, func.date_trunc(interval, OrderEvent.at, zone))).label("slot")
    answers = (
        scope(select(reviewed, func.count().label("n")).join(Order, Order.id == OrderEvent.order_id), user)
        .where(OrderEvent.from_status == S.NEEDS_REVIEW, OrderEvent.actor_id.is_not(None), OrderEvent.at >= start)
        .group_by(text("slot"))
    )
    if person:
        answers = answers.where(OrderEvent.actor_id == person)
    resolved = {r.slot: r.n for r in db.execute(answers)}
    keys = ("submitted", "completed", "first_pass", "first_pass_rate", "average_ms")
    empty = {"submitted": 0, "completed": 0, "first_pass": 0, "first_pass_rate": None, "average_ms": None}
    return [
        {"day": d, "resolved": resolved.get(d, 0), **({k: found[d][k] for k in keys} if d in found else empty)}
        for d in slots
    ]


def team_average(db: Session, viewer: User, start: datetime, end: datetime) -> dict[str, Any]:
    """The team's results per person who submitted something. Only for people who may see everyone."""
    data = summary(db, viewer, start, end)
    people = db.scalar(_within(select(func.count(func.distinct(Order.submitted_by))), start, end)) or 1
    return {
        "submitted": data["submitted"] / people, "completed": data["completed"] / people,
        "resolved": data["resolved"] / people, "first_pass_rate": data["first_pass_rate"],
        "average_ms": data["average_ms"],
    }  # fmt: skip


def recent_days(db: Session, days: int) -> dict[UUID, list[int]]:
    """POs per day for each person, for the small charts on the user cards."""
    slots, zone = _slots("day", days), get_settings().business_timezone
    day = func.date(func.timezone(zone, Order.created_at)).label("slot")
    start = datetime.combine(slots[0], time.min, get_settings().tz)
    rows = db.execute(
        select(Order.submitted_by, day, func.count().label("n"))
        .where(Order.created_at >= start)
        .group_by(Order.submitted_by, text("slot"))
    )
    out: dict[UUID, list[int]] = {}
    for person, d, n in rows:
        out.setdefault(person, [0] * days)[slots.index(d)] = n
    return out


def by_person(db: Session, start: datetime, end: datetime) -> list[dict[str, Any]]:
    resolved = _resolved(db, start, end)
    joined = (Order.submitted_by == User.id) & (Order.created_at >= start) & (Order.created_at < end)
    rows = db.execute(
        select(User.id, User.full_name, User.username, User.status, User.last_login_at, *_measures())
        .outerjoin(Order, joined)
        .group_by(User.id)
        .having((User.status != "deleted") | (func.count(Order.id) > 0))
        .order_by(User.full_name)
    )
    return [{**_shape(r), "resolved": resolved.get(r.id, 0)} for r in rows]


def by_vendor(db: Session, start: datetime, end: datetime, person: UUID | None = None) -> list[dict[str, Any]]:
    vendor = func.coalesce(Order.vendor, "Not identified").label("vendor")
    query = _within(select(vendor, *_measures()), start, end)
    if person:
        query = query.where(Order.submitted_by == person)
    return [_shape(r) for r in db.execute(query.group_by(vendor).order_by(vendor))]


def by_issue(db: Session, start: datetime, end: datetime, person: UUID | None = None) -> list[dict[str, Any]]:
    query = (
        select(OrderIssue.kind, func.count(func.distinct(OrderIssue.order_id)).label("orders"))
        .where(OrderIssue.created_at >= start, OrderIssue.created_at < end)
        .group_by(OrderIssue.kind)
        .order_by(func.count(func.distinct(OrderIssue.order_id)).desc())
    )
    if person:
        query = query.join(Order, Order.id == OrderIssue.order_id).where(Order.submitted_by == person)
    return [dict(r._mapping) for r in db.execute(query)]


def before(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """The same weekday(s) one or more weeks earlier. A day still in progress is compared up to the same time."""
    now = datetime.now(end.tzinfo)
    back = timedelta(weeks=max(1, -(-(end - start).days // 7)))
    return start - back, min(end, now) - back


def hours(db: Session, start: datetime, end: datetime, person: UUID | None) -> list[dict[str, int]]:
    """How many POs arrive in each hour of the business day."""
    local = func.timezone(get_settings().business_timezone, Order.created_at)
    hour = cast(extract("hour", local), Integer).label("hour")
    query = _within(select(hour, func.count().label("orders")), start, end)
    if person:
        query = query.where(Order.submitted_by == person)
    return [{"hour": r.hour, "orders": r.orders} for r in db.execute(query.group_by(hour).order_by(hour))]


def retries(db: Session, start: datetime, end: datetime) -> int:
    """Times a temporary fault sent an order back to the queue."""
    return (
        db.scalar(
            select(func.count())
            .select_from(OrderEvent)
            .where(
                OrderEvent.from_status.in_([S.EXTRACTING, S.VALIDATING]),
                OrderEvent.to_status == S.QUEUED,
                OrderEvent.at >= start,
                OrderEvent.at < end,
            )
        )
        or 0
    )
