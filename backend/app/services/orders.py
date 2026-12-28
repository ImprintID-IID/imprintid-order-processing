"""Reading orders and acting on them. Every function limits results to what the person may see."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.orm import Session, defer, joinedload, selectinload

from ..core import audit
from ..core.audit import Origin
from ..core.config import get_settings
from ..core.errors import conflict, invalid, not_found
from ..core.permissions import P, permissions_of
from ..engine import flow, queue
from ..engine.pipeline import finish, same_lines
from ..engine.states import S
from ..engine.validation import normal
from ..integrations.business_central import business_central
from ..models import Batch, CodeMapping, Document, Notification, Order, OrderIssue, OrderLine, OrderNote, User

PRIORITIES = ["Regular", "Urgent", "Super Urgent"]


def scope(query: Select, user: User) -> Select:
    """An employee sees orders they submitted or were given. Applied to every order query."""
    if P.ORDERS_ALL in permissions_of(user.role):
        return query
    return query.where(or_(Order.owner_id == user.id, Order.submitted_by == user.id))


def get(db: Session, user: User, order_id: UUID, *, lock: bool = False) -> Order:
    if db.scalar(scope(select(Order.id).where(Order.id == order_id), user)) is None:
        raise not_found("order")
    order = flow.lock(db, order_id) if lock else db.get(Order, order_id)
    assert order is not None
    return order


# ---- Search ----
def day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, get_settings().tz)


EARLIEST = date(2020, 1, 1)


def period(start: date | None, end: date | None) -> tuple[datetime, datetime]:
    today = datetime.now(get_settings().tz).date()
    start, end = start or today, end or today
    if start > end:
        raise invalid("The start date must be before the end date.")
    if start < EARLIEST or end > today + timedelta(days=366):
        raise invalid("Choose dates from 2020 to today.")
    return day_start(start), day_start(end + timedelta(days=1))


def _like(value: str) -> str:
    return "%" + value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


SORTS = {
    "reference": Order.reference, "status": Order.status, "po_number": Order.po_number,
    "customer_name": Order.customer_name, "vendor": Order.vendor, "priority": Order.priority,
    "so_number": Order.so_number, "order_value": Order.order_value, "created_at": Order.created_at,
    "processing_ms": Order.processing_ms, "updated_at": Order.status_changed_at, "filename": Document.filename,
    "customer_email": Order.customer_email, "batch": Batch.reference, "submitted_by": User.full_name,
}  # fmt: skip


def search(user: User, f: dict[str, Any]) -> Select:
    start, end = period(f.get("start"), f.get("end"))
    query = scope(
        select(Order)
        .join(Order.document)
        .join(Order.batch)
        .join(User, User.id == Order.submitted_by)
        .where(Order.created_at >= start, Order.created_at < end),
        user,
    )
    if q := f.get("q"):
        like = _like(q)
        columns = [
            Order.reference, Order.po_number, Order.so_number, Order.customer_name, Order.customer_no,
            Order.customer_email, Document.filename, Batch.reference,
        ]  # fmt: skip
        query = query.where(or_(*(c.ilike(like) for c in columns)))
    if customer := f.get("customer"):
        like = _like(customer)
        query = query.where(
            or_(
                Order.customer_name.ilike(like),
                Order.customer_no.ilike(like),
                Order.customer_email.ilike(like),
            )
        )
    for name, column in {"po": Order.po_number, "so": Order.so_number, "batch": Batch.reference}.items():
        if f.get(name):
            query = query.where(column.ilike(_like(f[name])))
    multiple: dict[str, Any] = {
        "status": Order.status, "vendor": Order.vendor, "priority": Order.priority, "source": Order.source,
    }  # fmt: skip
    for name, column in multiple.items():
        if f.get(name):
            query = query.where(column.in_(f[name]))
    if f.get("reviewed") or f.get("issue"):
        asked = select(OrderIssue.id).where(OrderIssue.order_id == Order.id)
        if f.get("reviewed"):
            asked = asked.where(OrderIssue.resolved_at.is_not(None))
        if f.get("issue"):
            asked = asked.where(OrderIssue.kind == f["issue"])
        query = query.where(asked.exists())
    if f.get("submitted_by"):
        query = query.where(Order.submitted_by == f["submitted_by"])
    return query


def page(db: Session, user: User, f: dict[str, Any], sort: str, down: bool, offset: int, limit: int):
    query = search(user, f)
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    column = SORTS.get(sort, Order.created_at)
    query = query.order_by((column.desc() if down else column.asc()).nulls_last(), Order.reference.desc())
    query = query.options(
        defer(Order.extraction),  # the whole text of the document, which a list doesn't show
        defer(Order.interpretation),
        joinedload(Order.document),
        joinedload(Order.batch),
        joinedload(Order.submitter),
        joinedload(Order.owner),
        selectinload(Order.issues),
    )
    return db.scalars(query.offset(offset).limit(limit)).unique().all(), total


def similar(db: Session, user: User, order: Order) -> list[Order]:
    """Recent Sales Orders of the same customer with an item in common, to help spot a repeat order."""
    items = {line.item_no for line in order.lines if line.item_no}
    if not order.customer_no or not items:
        return []
    query = scope(
        select(Order).where(
            Order.id != order.id, Order.customer_no == order.customer_no, Order.status == S.COMPLETED,
            Order.created_at < order.created_at, Order.lines.any(OrderLine.item_no.in_(items)),
        ),
        user,
    )  # fmt: skip
    return list(db.scalars(query.order_by(Order.created_at.desc()).limit(3)))


# ---- Actions ----
def add_note(db: Session, user: User, order_id: UUID, text: str, *, origin: Origin) -> None:
    order = get(db, user, order_id)
    if not text.strip():
        raise invalid("Write a note first.", field="text")
    db.add(OrderNote(order_id=order.id, author_id=user.id, text=text.strip()))
    audit.record(
        db, "order.note_added", actor=user.id, target=("order", order.id), origin=origin, reference=order.reference
    )
    db.commit()


def resume(db: Session, user: User, order_id: UUID, fixes: dict[str, Any], *, origin: Origin) -> Order:
    """Save an employee's answers and carry on. The answers are checked again before anything is created."""
    order = get(db, user, order_id, lock=True)
    if order.status != S.NEEDS_REVIEW:
        raise conflict("This order no longer needs review.", "wrong_status")
    bc, reason = business_central(), (fixes.get("reason") or "").strip()
    decisions, summary = dict(order.decisions), dict[str, Any]()
    open_kinds = {i.kind for i in order.issues if i.resolved_at is None}

    if "so_check" in open_kinds and (fixes.get("po_number") or fixes.get("customer_no")):
        raise conflict("A Sales Order already exists for this PO, so its number and customer can’t change now.")
    if fixes.get("po_number"):
        order.po_number = summary["po_number"] = fixes["po_number"].strip()
    if fixes.get("ship_to"):
        order.ship_to = {"text": fixes["ship_to"].strip()}
        summary["ship_to"] = "entered"
    if number := fixes.get("customer_no"):
        customer = bc.customer(number)
        if customer is None:
            raise invalid("This customer isn’t in Business Central.", field="customer_no")
        order.customer_no, order.customer_name = customer.number, customer.name
        decisions["customer"] = True
        summary["customer_no"] = customer.number
        if fixes.get("remember"):
            _propose(db, user, order, "customer_email", order.customer_email, customer.number)

    lines = {line.line_no: line for line in order.lines}
    for fix in fixes.get("lines") or []:
        line = lines.get(fix["line_no"])
        if line is None:
            line = OrderLine(line_no=fix["line_no"], order_id=order.id)
            order.lines.append(line)
            lines[line.line_no] = line
        _fix_line(db, user, order, line, fix, reason, bool(fixes.get("remember")))
    if fixes.get("lines"):
        summary["lines"] = [{k: str(v) for k, v in x.items() if v is not None} for x in fixes["lines"]]

    if fixes.get("imprint") is not None and "customization" in open_kinds:
        decisions["imprint"] = summary["imprint"] = fixes["imprint"].strip()
        for line in order.lines:
            line.imprint = line.imprint or decisions["imprint"]
    if fixes.get("accept_vendor") and "vendor" in open_kinds:
        _need(reason, "Enter a reason for keeping this vendor as it is.")
        decisions["vendor"] = summary["accept_vendor"] = True
    if fixes.get("not_duplicate") and "duplicate" in open_kinds:
        _need(reason, "Enter a reason why this isn’t a duplicate.")
        decisions["not_duplicate"] = summary["not_duplicate"] = True

    if fixes.get("reading_checked") and "check" in open_kinds:
        decisions["reading_checked"] = summary["reading_checked"] = True
    if fixes.get("so_checked") and "so_check" in open_kinds:
        decisions["so_checked"] = summary["so_checked"] = True

    if not summary and "rejected" not in open_kinds:
        raise invalid("Answer at least one of the open questions.")
    order.decisions = decisions
    _close_issues(db, order, user, {**summary, "reason": reason})
    order.attempts = 0
    flow.move(db, order, S.VALIDATING, actor=user.id, reason=reason or "Corrected in review")
    queue.put(db, order)
    audit.record(
        db, "order.corrected", actor=user.id, target=("order", order.id), origin=origin,
        reference=order.reference, fields=sorted(summary), reason=reason,
    )  # fmt: skip
    db.commit()
    return order


def _need(reason: str, message: str) -> None:
    if not reason:
        raise invalid(message, field="reason")


def _fix_line(
    db: Session, user: User, order: Order, line: OrderLine, fix: dict[str, Any], reason: str, remember: bool
) -> None:
    bc = business_central()
    if number := fix.get("item_no"):
        item = bc.item(number)
        if item is None:
            raise invalid("This item isn’t in Business Central.", field="item_no", line_no=line.line_no)
        if item.number != line.item_no:
            line.variant_code = line.variant_source = line.price_choice = None
        line.item_no, line.item_description, line.item_source = item.number, item.description, "employee"
        if remember and order.customer_no and (key := normal(line.raw_code or line.raw_description)):
            _propose(db, user, order, "item", key, item.number)
    if fix.get("variant_code"):
        if not line.item_no or fix["variant_code"] not in {v.code for v in bc.variants(line.item_no)}:
            raise invalid("This color or size isn’t valid for the item.", field="variant_code", line_no=line.line_no)
        line.variant_code, line.variant_source = fix["variant_code"], "employee"
        key = normal(f"{line.raw_color} {line.raw_size}")
        if remember and order.customer_no and key:
            _propose(db, user, order, "variant", key, line.variant_code or "", line.item_no)
    if fix.get("quantity") is not None:
        if fix["quantity"] <= 0:
            raise invalid("Enter a quantity above zero.", field="quantity", line_no=line.line_no)
        if line.quantity != fix["quantity"]:
            line.price_choice = None
        line.quantity = Decimal(fix["quantity"])
    if fix.get("price_choice"):
        if fix["price_choice"] == "po":
            if line.po_unit_price is None:
                raise invalid("The PO has no price for this line.", field="price_choice", line_no=line.line_no)
            _need(reason, "Enter a reason for using the PO price.")
        line.price_choice = fix["price_choice"]
    if fix.get("imprint") is not None:
        line.imprint = fix["imprint"].strip()


def _propose(
    db: Session, user: User, order: Order, kind: str, source: str, target: str, item_no: str | None = None
) -> None:
    """Suggest a mapping. It changes nothing until an Admin approves it."""
    customer = "" if kind == "customer_email" else (order.customer_no or "")
    same = select(CodeMapping.id).where(
        CodeMapping.kind == kind, CodeMapping.customer_no == customer, CodeMapping.item_no == (item_no or ""),
        CodeMapping.source_value == source, CodeMapping.target_code == target,
        CodeMapping.status.in_(["proposed", "approved"]),
    )  # fmt: skip
    if db.scalar(same) is None:
        db.add(
            CodeMapping(
                kind=kind, customer_no=customer, item_no=item_no or "", source_value=source, target_code=target,
                proposed_by=user.id, order_id=order.id,
            )
        )  # fmt: skip


def _close_issues(db: Session, order: Order, user: User, resolution: dict[str, Any]) -> None:
    db.execute(
        update(OrderIssue)
        .where(OrderIssue.order_id == order.id, OrderIssue.resolved_at.is_(None))
        .values(resolved_at=datetime.now(UTC), resolved_by=user.id, resolution=resolution)
    )


def retry(db: Session, user: User, order_id: UUID, *, origin: Origin) -> Order:
    order = get(db, user, order_id, lock=True)
    if order.status != S.FAILED or not order.can_retry:
        raise conflict("Only a failed order with a temporary problem can be retried.", "wrong_status")
    order.attempts = 0
    order.retried += 1
    flow.move(db, order, S.QUEUED, actor=user.id, reason="Retried")
    queue.put(db, order)
    audit.record(
        db,
        "order.retried",
        actor=user.id,
        target=("order", order.id),
        origin=origin,
        reference=order.reference,
    )
    db.commit()
    return order


def cancel(db: Session, user: User, order_id: UUID, reason: str, *, origin: Origin) -> Order:
    order = get(db, user, order_id, lock=True)
    if order.status == S.CREATING_SO:
        raise conflict("The Sales Order is being created, so this can’t be cancelled now.", "wrong_status")
    if order.creation_attempted_at:
        # The last try may have created the order without us hearing back.
        bc = business_central()
        created = bc.find_order(order.reference, order.customer_no or "", order.po_number or "")
        waited = (datetime.now(UTC) - order.creation_attempted_at).total_seconds()
        if created and order.status == S.FAILED and same_lines(order, created):
            finish(db, order, created)
            db.commit()
            raise conflict(f"This order was already created as {created.number}, so it can’t be cancelled.")
        if created:
            raise conflict(f"Business Central has Sales Order {created.number} for this PO. Delete it there first.")
        if waited < bc.settle_seconds():
            raise conflict("A Sales Order may still appear in Business Central. Try again in 10 minutes.")
    flow.move(db, order, S.CANCELLED, actor=user.id, reason=reason or "Cancelled")
    _close_issues(db, order, user, {"cancelled": True})
    queue.remove(db, order.id)
    audit.record(
        db,
        "order.cancelled",
        actor=user.id,
        target=("order", order.id),
        origin=origin,
        reference=order.reference,
    )
    db.commit()
    return order


def confirm_duplicate(db: Session, user: User, order_id: UUID, *, origin: Origin) -> Order:
    order = get(db, user, order_id, lock=True)
    if not any(i.kind == "duplicate" and i.resolved_at is None for i in order.issues):
        raise conflict("This order isn’t marked as a possible duplicate.", "wrong_status")
    flow.move(db, order, S.DUPLICATE, actor=user.id, reason="Confirmed as a duplicate")
    _close_issues(db, order, user, {"duplicate": True})
    audit.record(
        db,
        "order.duplicate",
        actor=user.id,
        target=("order", order.id),
        origin=origin,
        reference=order.reference,
    )
    db.commit()
    return order


def reopen_duplicate(db: Session, user: User, order_id: UUID, reason: str, *, origin: Origin) -> Order:
    """An Admin can reverse a duplicate decision. The order goes back to review."""
    _need(reason.strip(), "Enter a reason.")
    order = get(db, user, order_id, lock=True)
    flow.move(db, order, S.NEEDS_REVIEW, actor=user.id, reason=reason)
    db.add(OrderIssue(order_id=order.id, kind="duplicate", message="Reopened. Decide whether this is a duplicate."))
    audit.record(
        db, "order.duplicate_reopened", actor=user.id, target=("order", order.id), origin=origin,
        reference=order.reference, reason=reason,
    )  # fmt: skip
    db.commit()
    return order


def reassign(db: Session, user: User, order_id: UUID, to: UUID, *, origin: Origin) -> Order:
    order = get(db, user, order_id, lock=True)
    _hand_over(db, user, order, _new_owner(db, to), origin)
    db.commit()
    return order


def _new_owner(db: Session, user_id: UUID | None) -> User:
    owner = db.get(User, user_id) if user_id else None
    if owner is None or owner.status != "active":
        raise invalid("Choose an active employee.")
    return owner


def unfinished_of(db: Session, owner: UUID) -> list[Order]:
    """Orders this person may still have to act on."""
    done = (S.COMPLETED, S.CANCELLED, S.DUPLICATE)
    query = select(Order).where(Order.owner_id == owner, Order.status.not_in(done))
    return list(db.scalars(query.order_by(Order.id).with_for_update(of=Order)))


def hand_over_all(db: Session, user: User, orders: list[Order], to: UUID | None, *, origin: Origin) -> None:
    """Part of closing an account. The caller commits."""
    owner = _new_owner(db, to)
    for order in orders:
        _hand_over(db, user, order, owner, origin)


def _hand_over(db: Session, user: User, order: Order, new_owner: User, origin: Origin) -> None:
    before = order.owner.full_name
    order.owner = new_owner
    text = f"{order.document.filename} was assigned to you by {user.full_name}."
    db.add(Notification(user_id=new_owner.id, order_id=order.id, kind="assigned", text=text[:500]))
    audit.record(
        db, "order.reassigned", actor=user.id, target=("order", order.id), origin=origin,
        reference=order.reference, before=before, after=new_owner.full_name,
    )  # fmt: skip
