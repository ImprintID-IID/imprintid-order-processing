"""Settings an Admin can change while the system runs. Every change is audited."""

from typing import Any

from sqlalchemy.orm import Session

from ..core import audit
from ..core.audit import Origin
from ..core.errors import invalid
from ..models import AppSetting, User

DEFAULTS: dict[str, Any] = {
    "processing_paused": False,  # emergency stop
    "vendors_off": [],  # vendor categories that can't be chosen for new uploads
    "price_tolerance_percent": 0.0,  # assumption: any price difference goes to review
}


def get(db: Session, key: str) -> Any:
    row = db.get(AppSetting, key, populate_existing=True)
    return row.value["v"] if row else DEFAULTS[key]


def all_settings(db: Session) -> dict[str, Any]:
    return {key: get(db, key) for key in DEFAULTS}


def update(db: Session, changes: dict[str, Any], *, actor: User, origin: Origin) -> dict[str, Any]:
    for key, value in changes.items():
        if key == "price_tolerance_percent" and not 0 <= value <= 100:
            raise invalid("Enter a tolerance between 0 and 100 percent.", field=key)
        before = get(db, key)
        if before == value:
            continue
        db.merge(AppSetting(key=key, value={"v": value}, updated_by=actor.id))
        audit.record(
            db,
            "settings.changed",
            actor=actor.id,
            target=("setting", key),
            origin=origin,
            before=before,
            after=value,
        )
    db.commit()
    return all_settings(db)
