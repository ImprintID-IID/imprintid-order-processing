"""Access tokens for Microsoft services, for the application itself. People never sign in here."""

import threading
import time

from ..core.config import get_settings
from . import http

BUSINESS_CENTRAL = "https://api.businesscentral.dynamics.com/.default"
# The audience ends with a slash, so the scope has two.
POWER_AUTOMATE = "https://service.flow.microsoft.com//.default"

_tokens: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


def token(scope: str) -> str:
    s = get_settings()
    with _lock:
        value, expires = _tokens.get(scope, ("", 0.0))
        if time.monotonic() < expires:
            return value
        assert s.entra_client_secret is not None
        try:
            answer = http.send(
                "Microsoft sign-in",
                "POST",
                f"https://login.microsoftonline.com/{s.entra_tenant_id}/oauth2/v2.0/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": s.entra_client_id,
                    "client_secret": s.entra_client_secret.get_secret_value(),
                    "scope": scope,
                },
            ).json()
        except http.ServiceRefused as exc:
            # Usually an expired secret or missing consent. An administrator fixes it, then orders are retried.
            raise http.ServiceDown("Microsoft refused the application’s sign-in. Check its secret.") from exc
        _tokens[scope] = (answer["access_token"], time.monotonic() + max(0, int(answer["expires_in"]) - 300))
        return answer["access_token"]


def forget() -> None:
    with _lock:
        _tokens.clear()
