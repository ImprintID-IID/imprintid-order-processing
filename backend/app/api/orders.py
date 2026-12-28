from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..core import audit
from ..core.config import get_settings
from ..core.errors import invalid
from ..core.permissions import P
from ..engine.issues import KINDS
from ..engine.states import CANCELLABLE, S
from ..engine.vendors import WORKFLOWS
from ..integrations.business_central import business_central
from ..integrations.storage import document_store
from ..models import Order, OrderEvent, OrderNote, User
from ..services import app_settings, exports, intake, orders
from .deps import DB, From, SignedIn, needs

router = APIRouter(tags=["Orders"])
MEDIA = {
    "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "tif": "image/tiff",
    "tiff": "image/tiff",
}  # fmt: skip


# ---- Upload and submit ----
@router.post("/uploads", status_code=201)
def upload(file: UploadFile, db: DB, p: SignedIn, origin: From):
    limit = get_settings().max_file_mb * 1024 * 1024
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise invalid(f"This file is larger than {get_settings().max_file_mb} MB.", "file_size")
    document = intake.save_document(db, p.user, file.filename or "document", data, origin=origin)
    return {"id": document.id, "filename": document.filename, "size": document.size}


@router.delete("/uploads/{document_id}", status_code=204)
def discard(document_id: UUID, db: DB, p: SignedIn):
    intake.discard_document(db, p.user, document_id)


class SubmissionItem(BaseModel):
    document_id: UUID
    customer_email: str = Field(max_length=254)
    priority: int = Field(0, ge=0, le=2)
    vendor: str | None = Field(None, max_length=30)
    instructions: str = Field("", max_length=4000)


class Submission(BaseModel):
    items: list[SubmissionItem] = Field(min_length=1, max_length=200)


@router.post("/submissions", status_code=201)
def submit(
    body: Submission, db: DB, p: SignedIn, origin: From,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=80)],
):  # fmt: skip
    batch = intake.submit(db, p.user, [i.model_dump() for i in body.items], idempotency_key, origin=origin)
    created = db.scalars(select(Order).where(Order.batch_id == batch.id).order_by(Order.reference)).all()
    return {"batch": batch.reference, "orders": [row_out(o) for o in created]}


# ---- Read ----
def row_out(o: Order) -> dict:
    return {
        "id": o.id,
        "reference": o.reference,
        "batch": o.batch.reference,
        "status": o.status,
        "priority": o.priority,
        "po_number": o.po_number,
        "customer_no": o.customer_no,
        "customer_name": o.customer_name,
        "customer_email": o.customer_email,
        "vendor": o.vendor or o.vendor_requested,
        "so_number": o.so_number,
        "so_url": o.so_url,
        "order_value": o.order_value,
        "created_at": o.created_at,
        "updated_at": o.status_changed_at,
        "completed_at": o.completed_at,
        "processing_ms": o.processing_ms,
        "submitted_by": o.submitter.full_name,
        "owner": o.owner.full_name,
        "owner_id": o.owner_id,
        "filename": o.document.filename,
        "extension": o.document.extension,
        "source": o.source,
        "failure_message": o.failure_message,
        "can_retry": o.can_retry,
        "can_cancel": S(o.status) in CANCELLABLE,
        "questions": list(dict.fromkeys(KINDS[i.kind] for i in o.issues if i.resolved_at is None)),
    }


class Filters(BaseModel):
    start: date | None = None
    end: date | None = None
    q: str = Field("", max_length=100)
    customer: str = Field("", max_length=100)
    po: str = Field("", max_length=100)
    so: str = Field("", max_length=100)
    batch: str = Field("", max_length=100)
    status: list[S] = []
    vendor: list[str] = []
    priority: list[int] = []
    source: list[str] = []
    submitted_by: UUID | None = None
    reviewed: bool = False  # only orders where someone answered a question
    issue: str = Field("", max_length=30)
    sort: str = "created_at"
    down: bool = True


class PageFilters(Filters):
    offset: int = Field(0, ge=0)
    limit: int = Field(25, ge=1, le=200)


@router.get("/orders")
def list_orders(db: DB, p: SignedIn, f: Annotated[PageFilters, Query()]):
    rows, total = orders.page(db, p.user, f.model_dump(), f.sort, f.down, f.offset, f.limit)
    return {"orders": [row_out(o) for o in rows], "total": total}


COLUMNS = {
    "reference": "Submission ID", "status": "Status", "po_number": "PO number", "customer_name": "Customer",
    "vendor": "Vendor", "priority": "Priority", "so_number": "BC SO number", "order_value": "Order value",
    "created_at": "Submitted", "processing_ms": "Duration (s)", "updated_at": "Last updated",
    "submitted_by": "Submitted by", "filename": "Original file",
    "customer_email": "Customer email", "batch": "Batch ID",
}  # fmt: skip
EXPORT_LIMIT = 20_000


@router.get("/orders/export")
def export(
    db: DB, p: SignedIn, origin: From, f: Annotated[Filters, Query()],
    kind: Literal["csv", "xlsx"] = "xlsx", columns: str = "",
):  # fmt: skip
    chosen = [c for c in columns.split(",") if c in COLUMNS] or list(COLUMNS)
    rows, total = orders.page(db, p.user, f.model_dump(), f.sort, f.down, 0, EXPORT_LIMIT)
    if total > EXPORT_LIMIT:
        raise invalid(f"This export has {total:,} orders. Narrow the filters to {EXPORT_LIMIT:,} or fewer.")
    tz = get_settings().tz

    def cell(o: dict, c: str):
        v = o[c]
        if c in ("created_at", "updated_at"):
            return v.astimezone(tz).strftime("%Y-%m-%d %H:%M")
        if c == "status":
            return v.replace("_", " ").capitalize()
        if c == "priority":
            return orders.PRIORITIES[v]
        if c == "processing_ms":
            return round(v / 1000)
        return float(v) if isinstance(v, Decimal) else v

    body = ([cell(o, c) for c in chosen] for o in map(row_out, rows))
    data = (exports.to_csv if kind == "csv" else exports.to_xlsx)([COLUMNS[c] for c in chosen], body)
    audit.record(db, "orders.exported", actor=p.user.id, origin=origin, count=total, format=kind)
    db.commit()
    media = "text/csv" if kind == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="orders.{kind}"'})


@router.get("/orders/{order_id}")
def detail(order_id: UUID, db: DB, p: SignedIn):
    o = orders.get(db, p.user, order_id)
    events = db.scalars(select(OrderEvent).where(OrderEvent.order_id == o.id).order_by(OrderEvent.id)).all()
    notes = db.scalars(select(OrderNote).where(OrderNote.order_id == o.id).order_by(OrderNote.id)).all()
    people = {e.actor_id for e in events} | {n.author_id for n in notes}
    names = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(people)))}
    return {
        **row_out(o),
        "instructions": o.instructions,
        "vendor_requested": o.vendor_requested,
        "ship_to": (o.ship_to or {}).get("text"),
        "requested_delivery": o.requested_delivery,
        "text": (o.extraction or {}).get("text", "")[:50_000],
        "read_method": (o.extraction or {}).get("method"),
        "attachments": (o.extraction or {}).get("attachments", []),
        "lines": [
            {
                "line_no": x.line_no,
                "raw_code": x.raw_code,
                "raw_description": x.raw_description,
                "raw_color": x.raw_color,
                "raw_size": x.raw_size,
                "quantity": x.quantity,
                "po_unit_price": x.po_unit_price,
                "bc_unit_price": x.bc_unit_price,
                "price_choice": x.price_choice,
                "imprint": x.imprint,
                "item_no": x.item_no,
                "item_description": x.item_description,
                "item_source": x.item_source,
                "variant_code": x.variant_code,
                "variant_source": x.variant_source,
            }
            for x in o.lines
        ],
        "issues": [
            {
                "id": i.id, "kind": i.kind, "title": KINDS[i.kind], "line_no": i.line_no, "message": i.message,
                "choices": i.choices,
            }
            for i in o.issues
            if i.resolved_at is None
        ],
        "history": [
            {"at": e.at, "status": e.to_status, "by": names.get(e.actor_id) if e.actor_id else None, "reason": e.reason}
            for e in events
        ],
        "notes": [{"id": n.id, "at": n.created_at, "by": names.get(n.author_id), "text": n.text} for n in notes],
        "similar": [
            {"id": x.id, "so_number": x.so_number, "po_number": x.po_number, "at": x.created_at, "value": x.order_value}
            for x in orders.similar(db, p.user, o)
        ],
    }  # fmt: skip


@router.get("/orders/{order_id}/document")
def document(order_id: UUID, db: DB, p: SignedIn, origin: From):
    o = orders.get(db, p.user, order_id)
    data = document_store().read(o.document.storage_key)
    audit.record(db, "document.opened", actor=p.user.id, target=("order", o.id), origin=origin, reference=o.reference)
    db.commit()
    return Response(
        data,
        media_type=MEDIA.get(o.document.extension, "application/octet-stream"),
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(o.document.filename, safe='')}",
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


# ---- Act ----
class LineFix(BaseModel):
    line_no: int = Field(ge=1, le=500)
    item_no: str | None = Field(None, max_length=40)
    variant_code: str | None = Field(None, max_length=40)
    quantity: Decimal | None = Field(None, max_digits=10, decimal_places=2)
    price_choice: Literal["bc", "po"] | None = None
    imprint: str | None = Field(None, max_length=500)


class Fixes(BaseModel):
    po_number: str | None = Field(None, max_length=80)
    customer_no: str | None = Field(None, max_length=40)
    ship_to: str | None = Field(None, max_length=400)
    imprint: str | None = Field(None, max_length=300)
    lines: list[LineFix] = Field(default=[], max_length=500)
    accept_vendor: bool = False
    not_duplicate: bool = False
    reading_checked: bool = False
    so_checked: bool = False
    remember: bool = False
    reason: str = Field("", max_length=400)


class Reason(BaseModel):
    reason: str = Field("", max_length=400)


@router.post("/orders/{order_id}/resume")
def resume(order_id: UUID, body: Fixes, db: DB, p: SignedIn, origin: From):
    return row_out(orders.resume(db, p.user, order_id, body.model_dump(), origin=origin))


class NewNote(BaseModel):
    text: str = Field(max_length=2000)


@router.post("/orders/{order_id}/notes", status_code=204)
def add_note(order_id: UUID, body: NewNote, db: DB, p: SignedIn, origin: From):
    orders.add_note(db, p.user, order_id, body.text, origin=origin)


@router.post("/orders/{order_id}/retry")
def retry(order_id: UUID, db: DB, p: SignedIn, origin: From):
    return row_out(orders.retry(db, p.user, order_id, origin=origin))


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: UUID, body: Reason, db: DB, p: SignedIn, origin: From):
    return row_out(orders.cancel(db, p.user, order_id, body.reason, origin=origin))


@router.post("/orders/{order_id}/confirm-duplicate")
def confirm_duplicate(order_id: UUID, db: DB, p: SignedIn, origin: From):
    return row_out(orders.confirm_duplicate(db, p.user, order_id, origin=origin))


@router.post("/orders/{order_id}/reopen-duplicate")
def reopen_duplicate(
    order_id: UUID, body: Reason, db: DB, origin: From,
    user: Annotated[User, Depends(needs(P.DUPLICATES_OVERRIDE))],
):  # fmt: skip
    return row_out(orders.reopen_duplicate(db, user, order_id, body.reason, origin=origin))


class NewOwner(BaseModel):
    user_id: UUID


@router.post("/orders/{order_id}/reassign")
def reassign(
    order_id: UUID,
    body: NewOwner,
    db: DB,
    origin: From,
    user: Annotated[User, Depends(needs(P.ORDERS_REASSIGN))],
):
    return row_out(orders.reassign(db, user, order_id, body.user_id, origin=origin))


# ---- Business Central lookups for review ----
@router.get("/catalog/customers")
def find_customers(p: SignedIn, q: Annotated[str, Query(min_length=2, max_length=100)]):
    return [{"code": c.number, "label": c.name, "detail": c.number} for c in business_central().search_customers(q)]


@router.get("/catalog/items")
def find_items(p: SignedIn, q: Annotated[str, Query(min_length=2, max_length=100)]):
    found = business_central().search_items(q)
    return [
        {"code": i.number, "label": i.description, "detail": ", ".join(filter(None, (i.number, i.vendor)))}
        for i in found
    ]


@router.get("/catalog/items/{item_no}/variants")
def find_variants(item_no: str, p: SignedIn):
    return [{"code": v.code, "label": v.description, "detail": v.code} for v in business_central().variants(item_no)]


@router.get("/catalog/vendors")
def vendors(p: SignedIn, db: DB):
    off = app_settings.get(db, "vendors_off")
    return [
        {"key": w.key, "rules_confirmed": w.rules_confirmed, "enabled": w.key not in off} for w in WORKFLOWS.values()
    ]
