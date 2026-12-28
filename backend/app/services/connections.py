"""The state of each outside service, for the Configuration page. Never includes keys or addresses."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..integrations import http
from ..integrations.business_central import business_central
from ..integrations.business_central.base import TemporaryBCError
from ..integrations.language_model import language_model
from ..integrations.ocr import AzureOcr, OcrUnavailable, ocr_provider
from ..models import OutgoingEvent


def overview(db: Session) -> list[dict[str, Any]]:
    s = get_settings()
    waiting, stuck, last = db.execute(
        select(
            func.count().filter(OutgoingEvent.next_try_at.is_not(None)),
            func.count().filter(OutgoingEvent.next_try_at.is_(None), OutgoingEvent.sent_at.is_(None)),
            func.max(OutgoingEvent.sent_at),
        )
    ).one()
    plan = {"azure_free": "Free plan: 2 pages per request and 4 MB per file", "azure_standard": "Standard plan"}
    sandbox = s.business_central_mode == "sandbox"
    return [
        {
            "key": "ocr",
            "name": "Azure text recognition",
            "on": s.ocr_mode != "off",
            "detail": plan.get(s.ocr_mode, "Scans and photos go to a person"),
        },
        {
            "key": "ai",
            "name": "AI reading",
            "on": s.ai_mode != "off",
            "detail": "Reads every PO. Values that aren’t in the document are removed"
            if s.ai_mode != "off"
            else "Fixed rules read common layouts. Others go to a person",
        },
        {
            "key": "business_central",
            "name": "Business Central",
            "on": sandbox,
            "detail": f"Sandbox “{s.bc_environment}”, company “{s.bc_company}”" if sandbox else "Simulated records",
        },
        {
            "key": "power_automate",
            "name": "Power Automate",
            "on": s.power_automate_url is not None,
            "detail": f"{waiting} waiting, {stuck} not delivered"
            if s.power_automate_url
            else "No alerts or SharePoint updates are sent",
            "last_sent_at": last,
        },
    ]


def check(key: str) -> dict[str, Any]:
    """Try a connection. Only reads, creates nothing and costs nothing."""
    try:
        if key == "ocr" and isinstance(ocr := ocr_provider(), AzureOcr):
            ocr.check()
        elif key == "ai" and (model := language_model()):
            model.check()
        elif key == "business_central" and get_settings().business_central_mode == "sandbox":
            business_central().check()
        else:
            return {"ok": False, "message": "This connection isn’t set up."}
    except (http.ServiceDown, OcrUnavailable, TemporaryBCError) as exc:
        return {"ok": False, "message": str(exc)}
    return {"ok": True, "message": "The connection works."}
