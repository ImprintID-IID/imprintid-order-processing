"""Takes one order from queued to a Sales Order, or to the person who must decide something.

Every step saves its result. If a worker stops, the next one continues from the saved status.
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import update
from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..core.db import transaction
from ..integrations import http
from ..integrations.business_central import business_central
from ..integrations.business_central.base import (
    BusinessCentral,
    NewOrder,
    NewOrderLine,
    RejectedByBC,
    SalesOrder,
    TemporaryBCError,
)
from ..integrations.storage import document_store
from ..models import Order, OrderIssue, OrderLine
from ..services import app_settings
from . import flow, queue
from .extraction import Unreadable, extract
from .interpretation import as_date
from .issues import Issue
from .queue import Lease, LeaseLost
from .reading import read_fields
from .states import RUNNING, S
from .validation import validate

log = logging.getLogger("iop.pipeline")
PAUSE_SECONDS = 15


def _open(db: Session, lease: Lease) -> Order:
    # Order row first, then job row: the same sequence as cancel and resume, so they can't deadlock.
    order = flow.lock(db, lease.order_id)
    queue.hold(db, lease)
    if order is None:
        raise LeaseLost
    return order


def run(lease: Lease) -> None:
    try:
        _run(lease)
    except LeaseLost:
        log.info("job no longer ours", extra={"order_id": str(lease.order_id)})
    except TemporaryBCError:
        _try_later(lease, "bc_unavailable", "Business Central didn’t respond.")
    except http.ServiceDown as exc:
        _try_later(lease, "service_down", str(exc))
    except Exception:
        # The log gets the error type and place, never document contents.
        log.exception("processing error", extra={"order_id": str(lease.order_id)})
        _try_later(lease, "internal", "An unexpected error stopped processing.")


def _run(lease: Lease) -> None:
    with transaction() as db:
        order = _open(db, lease)
        if lease.recovered:
            order.attempts += 1
        if S(order.status) is S.QUEUED:
            flow.move(db, order, S.PROCESSING)
        if S(order.status) is S.PROCESSING:
            flow.move(db, order, S.EXTRACTING)
        status = S(order.status)
        exhausted = order.attempts > len(get_settings().retry_delays_seconds)
        document, extraction, finished = order.document, order.extraction, order.interpretation is not None
    if status not in RUNNING:
        with transaction() as db:
            queue.remove(db, lease.order_id)
        return
    if exhausted:
        return _try_later(lease, "internal", "Processing stopped several times.")

    if status is S.EXTRACTING:
        if not finished and extraction is None:
            try:
                extraction = extract(document.extension, document_store().read(document.storage_key))
            except Unreadable as exc:
                with transaction() as db:
                    order = _open(db, lease)
                    order.interpretation = {}
                    _ask(db, order, [Issue("document", str(exc))])
                return
            # Saved on its own, so a problem in the next step doesn't use up more OCR pages.
            with transaction() as db:
                order = _open(db, lease)
                order.extraction, order.pages = extraction, extraction.get("pages") or 0
        po = None if finished or extraction is None else read_fields(extraction)
        with transaction() as db:
            order = _open(db, lease)
            if po is not None:
                _save_interpretation(order, po)
            flow.move(db, order, S.VALIDATING)
        status = S.VALIDATING

    bc = business_central()
    if status is S.VALIDATING:
        with transaction() as db:
            order = _open(db, lease)
            # After an unclear earlier try, find out first whether the order exists.
            if order.creation_attempted_at:
                created = _find(bc, order)
                if created is None and (wait := _unsettled(bc, order)):
                    queue.put(db, order, wait)
                    return
                if created:
                    flow.move(db, order, S.CREATING_SO)
                    _check_and_finish(db, order, created)
                    return
                order.creation_attempted_at = None
            issues = validate(db, bc, order)
            if issues:
                _ask(db, order, issues)
                return
            if app_settings.get(db, "processing_paused"):
                queue.put(db, order, PAUSE_SECONDS)
                return
            flow.move(db, order, S.CREATING_SO)

    _create(lease, bc)


def _save_interpretation(order: Order, po: dict) -> None:
    order.interpretation = po
    order.po_number = " ".join(po["po_number"].split())[:80] if po["po_number"] else None
    order.requested_delivery = as_date(po["requested_delivery"])
    order.ship_to = {"text": po["ship_to"]} if po["ship_to"] else None
    shared = po["imprints"][0] if len(po["imprints"]) == 1 else ""
    order.lines = [
        OrderLine(
            line_no=n,
            raw_code=x["code"][:120],
            raw_description=x["description"][:500],
            raw_color=x["color"][:120],
            raw_size=x["size"][:60],
            quantity=Decimal(x["quantity"]) if x["quantity"] else None,
            po_unit_price=Decimal(x["unit_price"]) if x["unit_price"] else None,
            imprint=(x["imprint"] or shared)[:500],
        )
        for n, x in enumerate(po["lines"], start=1)
    ]


def _ask(db: Session, order: Order, issues: list[Issue]) -> None:
    """Replace the open questions with the current ones and wait for an employee."""
    db.execute(
        update(OrderIssue)
        .where(OrderIssue.order_id == order.id, OrderIssue.resolved_at.is_(None))
        .values(resolved_at=datetime.now(UTC), resolution={"replaced": True})
    )
    db.add_all(
        OrderIssue(order_id=order.id, kind=i.kind, line_no=i.line_no, message=i.message[:500], choices=i.choices)
        for i in issues
    )
    flow.move(db, order, S.NEEDS_REVIEW, reason=issues[0].message[:500])
    queue.remove(db, order.id)


def _find(bc: BusinessCentral, order: Order) -> SalesOrder | None:
    return bc.find_order(order.reference, order.customer_no or "", order.po_number or "")


def _unsettled(bc: BusinessCentral, order: Order) -> float:
    """Seconds until an earlier try can no longer produce an order. 0 when there was none."""
    if order.creation_attempted_at is None:
        return 0
    passed = (datetime.now(UTC) - order.creation_attempted_at).total_seconds()
    return max(0.0, bc.settle_seconds() - passed)


def _price(line: OrderLine) -> Decimal:
    return (line.po_unit_price if line.price_choice == "po" else line.bc_unit_price) or Decimal(0)


def _create(lease: Lease, bc: BusinessCentral) -> None:
    with transaction() as db:
        order = _open(db, lease)
        if S(order.status) is not S.CREATING_SO:
            raise LeaseLost
        new = NewOrder(
            reference=order.reference,
            customer_no=order.customer_no or "",
            external_document_no=order.po_number or "",
            ship_to=order.ship_to or {},
            submitted_by=order.submitter.username,
            requested_delivery=order.requested_delivery,
            lines=[
                NewOrderLine(
                    item_no=x.item_no or "",
                    variant_code=x.variant_code or "",
                    quantity=x.quantity or Decimal(0),
                    unit_price=_price(x),
                    imprint=x.imprint,
                )
                for x in order.lines
            ],
        )
    # An earlier try may have worked without us hearing back, so always look first.
    created = bc.find_order(new.reference, new.customer_no, new.external_document_no)
    if created is None:
        with transaction() as db:
            order = _open(db, lease)
            if wait := _unsettled(bc, order):
                queue.put(db, order, wait)
                return
            order.creation_attempted_at = datetime.now(UTC)
        try:
            bc.create_order(new)
        except RejectedByBC as exc:
            with transaction() as db:
                order = _open(db, lease)
                order.creation_attempted_at = None
                _ask(db, order, [Issue("rejected", f"Business Central refused this order. {exc}")])
            return
        except TemporaryBCError as exc:
            if not exc.uncertain:
                with transaction() as db:
                    _open(db, lease).creation_attempted_at = None
            raise
        # Read back to verify
        created = bc.find_order(new.reference, new.customer_no, new.external_document_no)
        if created is None:
            raise TemporaryBCError("The new order can't be read back")
    with transaction() as db:
        _check_and_finish(db, _open(db, lease), created)


def same_lines(order: Order, created: SalesOrder) -> bool:
    if len(order.lines) != len(created.lines):
        return False
    return all(
        (ours.item_no, ours.variant_code or "", ours.quantity) == (x.item_no, x.variant_code, x.quantity)
        and abs(_price(ours) - x.unit_price) < Decimal("0.01")
        for ours, x in zip(order.lines, created.lines, strict=True)
    )


def _check_and_finish(db: Session, order: Order, created: SalesOrder) -> None:
    """Complete the order if Business Central holds what was sent. Otherwise a person looks at it."""
    order.creation_attempted_at = order.creation_attempted_at or datetime.now(UTC)
    if order.decisions.get("so_checked") or same_lines(order, created):
        finish(db, order, created)
        return
    text = f"Sales Order {created.number} in Business Central doesn’t match this PO. Correct or delete it there first."
    _ask(db, order, [Issue("so_check", text)])


def finish(db: Session, order: Order, created: SalesOrder) -> None:
    order.so_number, order.so_url, order.order_value = created.number, created.url, created.total
    if created.released:
        log.error("sales order was released in Business Central", extra={"order_id": str(order.id)})
    flow.move(db, order, S.COMPLETED, reason="Released in Business Central, check it" if created.released else "")
    queue.remove(db, order.id)


def _try_later(lease: Lease, code: str, message: str) -> None:
    delays = get_settings().retry_delays_seconds
    try:
        with transaction() as db:
            order = _open(db, lease)
            status = S(order.status)
            if status not in RUNNING:
                queue.remove(db, order.id)
                return
            if order.attempts >= len(delays):
                order.failure_code, order.failure_message, order.can_retry = code, message, True
                flow.move(db, order, S.FAILED, reason=message)
                queue.remove(db, order.id)
                return
            delay = delays[order.attempts]
            order.attempts += 1
            # An order being created keeps its status, because it may already exist.
            if status in (S.EXTRACTING, S.VALIDATING):
                flow.move(db, order, S.QUEUED, reason=f"{message} Trying again.")
            queue.put(db, order, delay)
    except LeaseLost:
        pass
