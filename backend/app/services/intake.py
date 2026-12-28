"""Accepts documents and creates orders. Every future source (email, API) must use submit()."""

import hashlib
from datetime import datetime
from pathlib import PurePath
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core import audit
from ..core.audit import Origin
from ..core.config import get_settings
from ..core.errors import conflict, invalid, not_found
from ..engine import flow, queue
from ..engine.extraction import SUPPORTED, matches_type
from ..engine.states import S
from ..engine.vendors import WORKFLOWS
from ..integrations.malware import is_clean
from ..integrations.storage import document_store
from ..models import Batch, DailyCounter, Document, Order, OrderEvent, User
from . import app_settings
from .users import EMAIL

HINTS = {"doc": "Save it as .docx or PDF first.", "xls": "Save it as .xlsx first."}


def save_document(db: Session, user: User, filename: str, data: bytes, *, origin: Origin) -> Document:
    name = PurePath(filename.replace("\\", "/")).name
    name = "".join(c for c in name if c.isprintable())[-255:] or "document"
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension not in SUPPORTED:
        raise invalid(f"This file type isn’t supported. {HINTS.get(extension, '')}".strip(), "file_type")
    if not data:
        raise invalid("This file is empty.", "file_empty")
    if not matches_type(extension, data):
        raise invalid(f"This file’s contents don’t match its .{extension} name.", "file_type")
    used = select(Order.id).where(Order.document_id == Document.id).exists()
    waiting = db.scalar(select(func.count()).select_from(Document).where(Document.uploaded_by == user.id, ~used)) or 0
    if waiting >= get_settings().max_unsubmitted_files:
        raise invalid("You have too many files that aren’t submitted. Submit or remove some first.", "too_many_files")
    db.commit()  # don't hold a database connection while the file is checked and saved
    if not is_clean(data):
        audit.record(db, "document.refused", actor=user.id, origin=origin, reason="malware", file=name[:100])
        db.commit()
        raise invalid("This file contains malware, so it wasn’t accepted. Tell your administrator.", "malware")
    key = document_store().save(data)
    document = Document(
        uploaded_by=user.id, filename=name, extension=extension, size=len(data),
        sha256=hashlib.sha256(data).hexdigest(), storage_key=key,
    )  # fmt: skip
    try:
        db.add(document)
        db.commit()
    except Exception:
        document_store().delete(key)
        raise
    return document


def _take_numbers(db: Session, name: str, count: int) -> tuple[str, int]:
    """Reserve a run of daily numbers. Returns the day and the first number."""
    day = datetime.now(get_settings().tz).date()
    last = db.execute(
        insert(DailyCounter)
        .values(name=name, day=day, value=count)
        .on_conflict_do_update(
            index_elements=[DailyCounter.name, DailyCounter.day], set_={"value": DailyCounter.value + count}
        )
        .returning(DailyCounter.value)
    ).scalar_one()
    return f"{day:%Y%m%d}", last - count + 1


def submit(
    db: Session, user: User, items: list[dict], idempotency_key: str, *, origin: Origin, source: str = "web"
) -> Batch:
    """Create one order per document. Sending the same key again returns the first result."""

    def earlier() -> Batch | None:
        return db.scalar(select(Batch).where(Batch.submitted_by == user.id, Batch.idempotency_key == idempotency_key))

    if batch := earlier():
        return batch
    if not 1 <= len(items) <= get_settings().max_files_per_batch:
        raise invalid(f"Submit between 1 and {get_settings().max_files_per_batch} files at a time.")
    ids = [i["document_id"] for i in items]
    documents = {
        d.id: d
        for d in db.scalars(
            select(Document).where(Document.id.in_(ids), Document.uploaded_by == user.id).with_for_update()
        )
    }
    if len(documents) != len(ids):
        raise not_found("uploaded file")
    vendors_off = app_settings.get(db, "vendors_off")
    for item in items:
        if not EMAIL.fullmatch(item["customer_email"]):
            raise invalid(f"Enter a full customer email for {documents[item['document_id']].filename}.")
        if item.get("vendor") and (item["vendor"] not in WORKFLOWS or item["vendor"] in vendors_off):
            raise invalid("Choose a vendor from the list, or automatic detection.")
    day, number = _take_numbers(db, "BAT", 1)
    batch = Batch(
        reference=f"BAT-{day}-{number:03d}",
        submitted_by=user.id,
        idempotency_key=idempotency_key,
        source=source,
    )
    db.add(batch)
    try:
        db.flush()
        _, first = _take_numbers(db, "SUB", len(items))
        for n, item in enumerate(items):
            order = Order(
                reference=f"SUB-{day}-{first + n:05d}",
                batch_id=batch.id,
                document_id=item["document_id"],
                submitted_by=user.id,
                owner_id=user.id,
                source=source,
                status=S.SUBMITTED,
                status_changed_at=batch.created_at,
                priority=item["priority"],
                customer_email=item["customer_email"].strip().lower(),
                instructions=item.get("instructions", "").strip(),
                vendor_requested=item.get("vendor") or None,
                attempts=0,
                processing_ms=0,
            )
            db.add(order)
            db.flush()
            db.add(OrderEvent(order_id=order.id, actor_id=user.id, to_status=S.SUBMITTED))
            flow.move(db, order, S.QUEUED)
            queue.put(db, order)
        audit.record(
            db, "orders.submitted", actor=user.id, target=("batch", batch.id), origin=origin,
            reference=batch.reference, count=len(items),
        )  # fmt: skip
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if batch := earlier():  # the same request arrived twice at once
            return batch
        raise conflict("One of these files was already submitted. Upload it again if you need to.") from exc
    return batch


def owned_document(db: Session, user: User, document_id: UUID) -> Document:
    document = db.get(Document, document_id)
    if document is None or document.uploaded_by != user.id:
        raise not_found("file")
    return document


def discard_document(db: Session, user: User, document_id: UUID) -> None:
    document = owned_document(db, user, document_id)
    if db.scalar(select(Order.id).where(Order.document_id == document.id)):
        raise conflict("This file was already submitted.")
    db.delete(document)
    db.commit()
    document_store().delete(document.storage_key)
