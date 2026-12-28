"""Add-only audit history. Values that could hold a secret are refused, not masked."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from ..models import AuditEvent

_FORBIDDEN = ("password", "secret", "token", "hash", "recovery_code", "otp", "mfa_code")


@dataclass(frozen=True)
class Origin:
    """Where a request came from."""

    ip: str | None = None
    user_agent: str | None = None


def _check(details: dict[str, Any]) -> None:
    for key, value in details.items():
        if any(word in key.lower() for word in _FORBIDDEN):
            raise ValueError(f"Audit details must not include '{key}'")
        if isinstance(value, dict):
            _check(value)


def record(
    db: Session,
    action: str,
    *,
    actor: UUID | None = None,
    target: tuple[str, object] | None = None,
    origin: Origin | None = None,
    **details: Any,
) -> None:
    _check(details)
    origin = origin or Origin()
    db.add(
        AuditEvent(
            action=action,
            actor_id=actor,
            target_type=target[0] if target else None,
            target_id=str(target[1]) if target else None,
            details=details,
            ip=origin.ip,
            user_agent=origin.user_agent,
        )
    )
