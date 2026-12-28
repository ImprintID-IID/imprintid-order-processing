"""The only place an order's status changes. Each change writes a history row."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.errors import conflict
from ..integrations import power_automate
from ..models import Notification, Order, OrderEvent, OrderIssue
from .issues import KINDS
from .states import ACTIVE, ALLOWED, S


def lock(db: Session, order_id: UUID) -> Order | None:
    return db.scalar(
        select(Order).where(Order.id == order_id).with_for_update().execution_options(populate_existing=True)
    )


def move(db: Session, order: Order, to: S, *, actor: UUID | None = None, reason: str = "") -> None:
    """Change the status of an order already locked by lock()."""
    current, at = S(order.status), datetime.now(UTC)
    if to not in ALLOWED[current]:
        raise conflict(f"This order is {current.replace('_', ' ')}, so that isn’t possible now.", "wrong_status")
    if current in ACTIVE:
        order.processing_ms += max(0, int((at - order.status_changed_at).total_seconds() * 1000))
    order.status, order.status_changed_at = to, at
    if to is S.NEEDS_REVIEW:
        order.reviewed = True
    if to is S.COMPLETED:
        order.completed_at = at
    if to is not S.FAILED:
        order.failure_code = order.failure_message = None
        order.can_retry = False
    db.add(
        OrderEvent(
            order_id=order.id, at=at, actor_id=actor, from_status=current, to_status=to, reason=reason,
            attempt=order.attempts,
        )
    )  # fmt: skip
    text = {
        S.NEEDS_REVIEW: f"{order.document.filename} needs your review.",
        S.COMPLETED: f"{order.so_number} was created for {order.customer_name}.",
        S.FAILED: f"{order.document.filename} failed. {order.failure_message or ''}".strip(),
    }.get(to)
    if text:
        db.add(Notification(user_id=order.owner_id, order_id=order.id, kind=to, text=text[:500]))
    if text or to is S.DUPLICATE:
        db.flush()
        kinds = db.scalars(
            select(OrderIssue.kind)
            .where(OrderIssue.order_id == order.id, OrderIssue.resolved_at.is_(None))
            .order_by(OrderIssue.created_at)
        )
        questions = list(dict.fromkeys(KINDS[k] for k in kinds)) if to is S.NEEDS_REVIEW else []
        power_automate.announce(db, order, to, questions)
    db.flush()
