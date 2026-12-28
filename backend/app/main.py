"""The API. Run with: uvicorn app.main:app"""

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .api import activity, admin, auth, insights, orders, users
from .api.deps import SAFE_METHODS
from .core.config import get_settings
from .core.db import engine
from .core.errors import AppError
from .core.logs import configure
from .integrations.business_central.base import TemporaryBCError
from .integrations.business_central.simulated import refuse_sample_data

log = logging.getLogger("iop.api")
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def _refuse_body(request: Request) -> JSONResponse | None:
    """Turn away oversized requests, and uploads without a session, before reading them."""
    if request.method in SAFE_METHODS:
        return None
    settings, path = get_settings(), request.url.path
    size = request.headers.get("content-length", "0")
    if "transfer-encoding" in request.headers or not size.isdigit():
        return JSONResponse({"code": "length_required", "message": "The size of the request is missing."}, 411)
    limit = settings.max_file_mb + 1 if path == "/api/v1/uploads" else 2
    if int(size) > limit * 1024 * 1024:
        return JSONResponse({"code": "too_large", "message": "This request is too large."}, 413)
    is_form = request.headers.get("content-type", "").startswith("multipart/")
    if is_form and settings.cookie_name not in request.cookies:
        return JSONResponse({"code": "signed_out", "message": "Your session has ended. Sign in again."}, 401)
    return None


@asynccontextmanager
async def _start(_: FastAPI) -> AsyncIterator[None]:
    refuse_sample_data()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    configure()
    show_docs = settings.environment == "development"
    app = FastAPI(
        title="ImprintID Automated Order Processing",
        docs_url="/api/docs" if show_docs else None,
        redoc_url=None,
        lifespan=_start,
        openapi_url="/api/openapi.json" if show_docs else None,
    )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        started, request_id = time.perf_counter(), uuid.uuid4().hex
        origin = request.headers.get("origin")
        if request.method not in SAFE_METHODS and origin and origin not in settings.allowed_origins:
            response = JSONResponse({"code": "origin", "message": "This request came from another site."}, 403)
        elif refused := _refuse_body(request):
            response = refused
        else:
            response = await call_next(request)
        for name, value in HEADERS.items():
            if not (show_docs and request.url.path == "/api/docs"):
                response.headers.setdefault(name, value)
        if settings.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        log.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": getattr(route, "path", "unmatched"),  # the pattern, so no IDs or search text
                "status": response.status_code,
                "ms": round((time.perf_counter() - started) * 1000),
            },
        )
        return response

    @app.exception_handler(AppError)
    async def expected(_: Request, exc: AppError):
        from fastapi.encoders import jsonable_encoder

        body = jsonable_encoder({"code": exc.code, "message": exc.message, **exc.extra})
        return JSONResponse(body, exc.status, headers=exc.headers)

    @app.exception_handler(TemporaryBCError)
    async def bc_unavailable(_: Request, exc: TemporaryBCError):
        message = "Business Central isn’t responding, so nothing was changed. Try again later."
        return JSONResponse({"code": "bc_unavailable", "message": message}, 503)

    @app.exception_handler(RequestValidationError)
    async def bad_request(_: Request, exc: RequestValidationError):
        # Only the place and message. The default answer would repeat what was sent, even passwords.
        problems = [{"field": ".".join(map(str, e["loc"][1:])), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse({"code": "invalid", "message": "Check the values you entered.", "problems": problems}, 422)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception):
        log.error("unhandled error", exc_info=(type(exc), exc, exc.__traceback__))
        return JSONResponse({"code": "server_error", "message": "Something went wrong. Try again."}, 500)

    for module in (auth, users, orders, insights, activity, admin):
        app.include_router(module.router, prefix="/api/v1")

    @app.get("/health/live", include_in_schema=False)
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready():
        with engine().connect() as connection:
            connection.execute(text("select 1"))
        return {"status": "ok"}

    return app


app = create_app()
