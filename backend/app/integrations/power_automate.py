"""Tells a Power Automate flow about order results, for alerts and SharePoint.

An event is saved in the same transaction as the status change, then sent in the background until
the flow accepts it. A flow can therefore receive the same event twice: it should ignore an event_id
that it has already handled. Orders never wait for Power Automate.

Sign-in: https://learn.microsoft.com/power-automate/oauth-authentication
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..core.db import transaction
from ..models import Order, OutgoingEvent
from . import entra, http

log = logging.getLogger("iop.power_automate")
RETRY_MINUTES = [1, 5, 15, 60, 180, 360, 720]
LEASE_MINUTES = 5


def announce(db: Session, order: Order, event: str, questions: list[str]) -> None:
    """Save an event. It holds what an alert or a SharePoint list needs, and no document contents."""
    if not get_settings().power_automate_url:
        return
    payload = {
        "event": event,
        "occurred_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "submission": order.reference,
        "file_name": order.document.filename,
        "po_number": order.po_number,
        "customer_number": order.customer_no,
        "customer_name": order.customer_name,
        "vendor": order.vendor or order.vendor_requested,
        "assigned_to": order.owner.full_name,
        "questions": questions,
        "sales_order": order.so_number,
        "sales_order_url": order.so_url,
        "order_value": None if order.order_value is None else float(order.order_value),
    }
    db.add(OutgoingEvent(order_id=order.id, payload=payload))


def send_next() -> bool:
    """Send one waiting event. Returns False when there is nothing to do."""
    s, now = get_settings(), datetime.now(UTC)
    if s.power_automate_url is None:
        return False
    with transaction() as db:
        event = db.scalar(
            select(OutgoingEvent)
            .where(OutgoingEvent.next_try_at <= now)
            .order_by(OutgoingEvent.next_try_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if event is None:
            return False
        event.next_try_at = now + timedelta(minutes=LEASE_MINUTES)  # another worker takes over if this one stops
        event_id, body = event.id, {"event_id": str(event.id), **event.payload}
    problem = ""
    try:
        headers = {}
        if s.power_automate_sign_in == "entra":
            headers["Authorization"] = f"Bearer {entra.token(entra.POWER_AUTOMATE)}"
        url = s.power_automate_url.get_secret_value()
        http.send("Power Automate", "POST", url, json=body, headers=headers)
    except http.ServiceDown as exc:
        problem = str(exc)
    except http.ServiceRefused as exc:
        problem = f"Power Automate refused the message ({exc.status})."
    with transaction() as db:
        event = db.get_one(OutgoingEvent, event_id)
        event.problem = problem
        if not problem:
            event.sent_at, event.next_try_at = datetime.now(UTC), None
        elif event.attempts < len(RETRY_MINUTES):
            event.next_try_at = datetime.now(UTC) + timedelta(minutes=RETRY_MINUTES[event.attempts])
        else:
            event.next_try_at = None
            log.error("event given up", extra={"order_id": str(event.order_id)})
        event.attempts += 1
    return True
