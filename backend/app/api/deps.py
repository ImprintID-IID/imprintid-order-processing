"""Checks shared by all endpoints: who is asking, from where, and whether they may."""

import threading
import time
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request, Response
from sqlalchemy.orm import Session

from ..core import security
from ..core.audit import Origin
from ..core.config import get_settings
from ..core.db import get_db
from ..core.errors import AppError
from ..core.permissions import P, permissions_of
from ..models import User
from ..services import auth

DB = Annotated[Session, Depends(get_db)]
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def request_origin(request: Request) -> Origin:
    agent = request.headers.get("user-agent", "")[:300]
    return Origin(request.client.host if request.client else None, "".join(c for c in agent if c.isprintable()))


From = Annotated[Origin, Depends(request_origin)]


def signing_in(request: Request, db: DB, origin: From) -> auth.Principal:
    """A valid session, even if sign-in isn't finished yet."""
    principal = auth.resolve(db, request.cookies.get(get_settings().cookie_name), origin)
    if principal is None:
        raise AppError(401, "signed_out", "Your session has ended. Sign in again.")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not security.same(sent, security.csrf_token(principal.token)):
            raise AppError(403, "csrf", "This page is out of date. Reload it and try again.")
    return principal


class _RateLimit:
    """Requests per user per minute. Each API copy counts separately."""

    def __init__(self) -> None:
        self._lock, self._minute, self._counts = threading.Lock(), 0, dict[object, int]()

    def check(self, key: object) -> None:
        minute = int(time.time() // 60)
        with self._lock:
            if minute != self._minute:
                self._minute, self._counts = minute, {}
            self._counts[key] = self._counts.get(key, 0) + 1
            over = self._counts[key] > get_settings().requests_per_minute
        if over:
            raise AppError(429, "rate_limited", "Too many requests. Wait a minute.", headers={"Retry-After": "60"})


_limit = _RateLimit()


def signed_in(request: Request, db: DB, p: Annotated[auth.Principal, Depends(signing_in)]) -> auth.Principal:
    if p.step is not auth.Step.DONE or not p.session.activated_at:
        raise AppError(403, "sign_in_unfinished", "Finish signing in first.", step=p.step)
    _limit.check(p.user.id)
    if request.headers.get("x-background") != "1":
        auth.touch(db, p)
    return p


SigningIn = Annotated[auth.Principal, Depends(signing_in)]
SignedIn = Annotated[auth.Principal, Depends(signed_in)]


def needs(permission: P) -> Callable[..., User]:
    def check(p: SignedIn) -> User:
        if permission not in permissions_of(p.user.role):
            raise AppError(403, "not_allowed", "You don’t have access to this.")
        return p.user

    return check


def set_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        s.cookie_name, token, max_age=s.session_max_hours * 3600, path="/", httponly=True,
        secure=s.cookie_secure, samesite="strict",
    )  # fmt: skip


def clear_cookie(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(s.cookie_name, path="/", httponly=True, secure=s.cookie_secure, samesite="strict")
