"""Profile pictures and personal highlights."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..core.errors import invalid
from ..engine.states import S
from ..models import Order, User, UserAvatar

COLORS = 6
MAX_IMAGE_BYTES = 150_000
HIGHLIGHT_DAYS = 63


def avatar_out(user: User) -> dict[str, Any]:
    a = user.avatar
    return {"color": a.color if a else None, "photo": int(a.updated_at.timestamp() * 1000) if a and a.image else None}


def _avatar(db: Session, user: User) -> UserAvatar:
    if user.avatar is None:
        user.avatar = UserAvatar(user_id=user.id)
    user.avatar.updated_at = datetime.now(UTC)
    return user.avatar


def set_color(db: Session, user: User, color: int) -> None:
    a = _avatar(db, user)
    a.color, a.image = color, None
    db.commit()


def set_photo(db: Session, user: User, data: bytes) -> None:
    """The browser sends a small JPEG. It is only ever served back as a JPEG."""
    if not data.startswith(b"\xff\xd8\xff") or not data.rstrip(b"\0").endswith(b"\xff\xd9"):
        raise invalid("This picture couldn’t be read. Try another one.")
    if len(data) > MAX_IMAGE_BYTES:
        raise invalid("This picture is too large.")
    _avatar(db, user).image = data
    db.commit()


def highlights(db: Session, person: UUID) -> dict[str, Any] | None:
    """Notable results from the last nine weeks."""
    tz = get_settings().tz
    rows = db.execute(
        select(
            Order.id, Order.created_at, Order.status, Order.customer_name, Order.processing_ms, Order.so_number,
            Order.retried, Order.reviewed,
        )
        .where(Order.submitted_by == person, Order.created_at >= func.now() - timedelta(days=HIGHLIGHT_DAYS))
        .order_by(Order.created_at)
    ).all()  # fmt: skip
    if not rows:
        return None
    days = Counter(r.created_at.astimezone(tz).date() for r in rows)
    done = [r for r in rows if r.status == S.COMPLETED]
    customers = Counter(r.customer_name for r in done if r.customer_name)
    run, best, best_day = 0, 0, None
    for r in rows:
        if r.status == S.COMPLETED and not r.reviewed and not r.retried:
            run += 1
            if run > best:
                best, best_day = run, r.created_at.astimezone(tz).date()
        elif r.reviewed or r.retried or r.status == S.FAILED:
            run = 0
    fastest = min(done, key=lambda r: r.processing_ms, default=None)
    day, day_count = days.most_common(1)[0]
    customer = customers.most_common(1)
    return {
        "busiest": {"day": day, "count": day_count},
        "streak": {"day": best_day, "count": best} if best > 1 else None,
        "fastest": {"id": fastest.id, "so_number": fastest.so_number, "ms": fastest.processing_ms} if fastest else None,
        "customer": {"name": customer[0][0], "count": customer[0][1]} if customer else None,
    }
