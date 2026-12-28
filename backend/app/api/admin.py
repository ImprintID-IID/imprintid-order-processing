from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..core import audit
from ..core.errors import conflict, not_found
from ..core.permissions import P
from ..models import CodeMapping, User
from ..services import app_settings, auth, connections
from .deps import DB, From, needs

router = APIRouter(tags=["Configuration"])
Settings = Annotated[User, Depends(needs(P.SETTINGS_MANAGE))]
Approver = Annotated[User, Depends(needs(P.MAPPINGS_APPROVE))]


@router.get("/settings")
def read_settings(db: DB, admin: Settings):
    return app_settings.all_settings(db)


class SettingChanges(BaseModel):
    processing_paused: bool | None = None
    price_tolerance_percent: float | None = None
    vendors_off: list[Literal["IID", "USPP", "XBRANDS", "China", "Mango"]] | None = None


@router.patch("/settings")
def change_settings(body: SettingChanges, db: DB, admin: Settings, origin: From):
    return app_settings.update(db, body.model_dump(exclude_none=True), actor=admin, origin=origin)


@router.get("/connections")
def list_connections(db: DB, admin: Settings):
    return connections.overview(db)


@router.post("/connections/{key}/check")
def check_connection(key: Literal["ocr", "ai", "business_central"], admin: Settings):
    return connections.check(key)


def _mapping_out(db: DB, m: CodeMapping) -> dict:
    def name(user_id: UUID | None) -> str | None:
        user = db.get(User, user_id) if user_id else None
        return user.full_name if user else None

    return {
        "id": m.id, "kind": m.kind, "customer_no": m.customer_no, "item_no": m.item_no,
        "source_value": m.source_value, "target_code": m.target_code, "status": m.status,
        "proposed_by": name(m.proposed_by), "proposed_at": m.proposed_at,
        "decided_by": name(m.decided_by), "decided_at": m.decided_at, "order_id": m.order_id,
    }  # fmt: skip


@router.get("/mappings")
def mappings(db: DB, admin: Approver, status: Literal["proposed", "approved", "rejected", "retired"] = "proposed"):
    query = select(CodeMapping).where(CodeMapping.status == status).order_by(CodeMapping.proposed_at.desc()).limit(500)
    return [_mapping_out(db, m) for m in db.scalars(query)]


class Decision(BaseModel):
    decision: Literal["approve", "reject", "retire"]


@router.post("/mappings/{mapping_id}/decision")
def decide(mapping_id: UUID, body: Decision, db: DB, admin: Approver, origin: From):
    m = db.get(CodeMapping, mapping_id, with_for_update=True)
    if m is None:
        raise not_found("mapping")
    needed = "approved" if body.decision == "retire" else "proposed"
    if m.status != needed:
        raise conflict("Someone already decided on this mapping. Refresh the list.")
    m.status = {"approve": "approved", "reject": "rejected", "retire": "retired"}[body.decision]
    m.decided_by, m.decided_at = admin.id, auth.now()
    audit.record(
        db, f"mapping.{m.status}", actor=admin.id, target=("mapping", m.id), origin=origin,
        kind=m.kind, customer_no=m.customer_no, source=m.source_value, code=m.target_code,
    )  # fmt: skip
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise conflict("An approved mapping for this value already exists. Retire it first.") from exc
    return _mapping_out(db, m)
