"""Hostile files, oversized requests, and who may call what."""

import asyncio
import io
import socket
import struct
import threading
import time
import zipfile

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from app import cli
from app.core.config import Settings, get_settings
from app.core.db import engine, transaction
from app.engine import isolation
from app.engine.native import Unreadable
from app.integrations import malware, ocr
from app.integrations.business_central.simulated import refuse_sample_data
from app.main import app
from app.models import AuditEvent

from .conftest import PO

OPEN = {("POST", "/api/v1/auth/sign-in"), ("GET", "/health/live"), ("GET", "/health/ready")}
# What a signed-in employee may call. Everything else must answer 403.
EMPLOYEE = {
    "/auth/me", "/auth/password", "/auth/mfa/setup", "/auth/mfa/confirm", "/auth/mfa/verify", "/auth/mfa/recovery-codes",
    "/auth/avatar/color", "/auth/avatar/photo", "/auth/sessions", "/auth/sessions/{session_id}", "/auth/sign-out",
    "/uploads", "/uploads/{document_id}", "/submissions", "/orders", "/orders/export", "/orders/{order_id}",
    "/orders/{order_id}/document", "/orders/{order_id}/resume", "/orders/{order_id}/notes", "/orders/{order_id}/retry",
    "/orders/{order_id}/cancel", "/orders/{order_id}/confirm-duplicate", "/catalog/customers", "/catalog/items",
    "/catalog/items/{item_no}/variants", "/catalog/vendors", "/dashboard", "/performance/mine", "/trend",
    "/profile/mine", "/users/{user_id}/photo", "/notifications", "/notifications/read", "/preferences", "/activity/mine",
}  # fmt: skip
ID = "00000000-0000-0000-0000-000000000000"


def routes():
    return [(m.upper(), path) for path, methods in app.openapi()["paths"].items() for m in methods]


def fill(path):
    for name in ("user_id", "order_id", "document_id", "mapping_id", "session_id"):
        path = path.replace("{" + name + "}", ID)
    return path.replace("{item_no}", "X").replace("{key}", "ocr")


def test_every_address_needs_a_session():
    found = routes()
    assert len(found) > 50
    anonymous = TestClient(app, base_url="https://testserver")
    for method, path in found:
        if (method, path) not in OPEN:
            assert anonymous.request(method, fill(path)).status_code == 401, (method, path)


def test_employees_reach_only_what_is_listed(employee):
    paths = {path.removeprefix("/api/v1") for _, path in routes()}
    assert paths >= EMPLOYEE, EMPLOYEE - paths
    for method, path in routes():
        path = path.removeprefix("/api/v1")
        if (method, "/api/v1" + path) in OPEN or path in EMPLOYEE or path.startswith("/health"):
            continue
        assert employee.call(method, fill(path)).status_code == 403, (method, path)


@pytest.mark.parametrize(("role", "count"), [("employee", 0), ("admin", 1)])
def test_someone_elses_order_looks_like_none(employee, person, submit, role, count):
    oid, other = submit(employee), person(role)
    assert len(other.get("/orders").json()["orders"]) == count
    for path in ("", "/document"):
        assert (other.get(f"/orders/{oid}{path}").status_code == 200) is bool(count)
    if not count:
        for action in ("resume", "retry", "cancel", "confirm-duplicate", "notes"):
            assert other.post(f"/orders/{oid}/{action}", {"text": "x"}).status_code == 404


# ---- Requests ----
def test_oversized_requests_are_refused_before_they_are_read(employee):
    big = {"content-length": str(27 * 1024 * 1024)}
    assert employee.http.post("/api/v1/uploads", headers=big).status_code == 413
    assert employee.http.post("/api/v1/auth/sign-in", headers={"content-length": "3000000"}).status_code == 413
    assert employee.http.post("/api/v1/auth/sign-in", content=iter([b"x"])).status_code == 411
    stranger = TestClient(app, base_url="https://testserver")
    assert stranger.post("/api/v1/uploads", files={"file": ("a.txt", b"x")}).status_code == 401


def test_unsubmitted_files_are_limited(employee, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_unsubmitted_files", 2)
    sent = [employee.post("/uploads", files={"file": ("a.txt", b"hello")}).status_code for _ in range(3)]
    assert sent == [201, 201, 422]


# ---- Hostile files ----
def test_files_are_opened_without_keys_and_with_limits(monkeypatch):
    seen = {}
    real = isolation.subprocess.run

    def spy(*args, **options):
        seen.update(options)
        return real(*args, **options)

    monkeypatch.setattr(isolation.subprocess, "run", spy)
    assert isolation.read_native("txt", b"hello")["text"] == "hello"
    assert set(seen["env"]) == {"PYTHONPATH"} and seen["timeout"] <= 60


def test_a_file_that_hangs_the_reader_goes_to_a_person(employee, submit, work, monkeypatch):
    monkeypatch.setattr(isolation, "TIMEOUT_SECONDS", 0.01)
    oid = submit(employee)
    work()
    o = employee.get(f"/orders/{oid}").json()
    assert o["status"] == "needs_review" and o["issues"][0]["kind"] == "document"


def test_a_file_that_unpacks_to_gigabytes_is_refused():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z, z.open("word/document.xml", "w", force_zip64=True) as f:
        for _ in range(300):
            f.write(b" " * 1024 * 1024)
    assert len(out.getvalue()) < 400_000
    for extension in ("docx", "xlsx"):
        with pytest.raises(Unreadable):
            isolation.read_native(extension, out.getvalue())


@pytest.mark.parametrize(
    "content",
    [
        "\n" * 900_000,
        "PO #" + " " * 900_000,
        "customer" + " " * 900_000,
        "ship to\n" * 100_000,
        "PO # " + "a-" * 400_000,
    ],
)
def test_strange_text_does_not_block_other_orders(employee, submit, work, content):
    submit(employee, content + "x")
    good = submit(employee)
    started = time.monotonic()
    work()
    assert time.monotonic() - started < 15
    assert employee.get(f"/orders/{good}").json()["status"] == "completed"


def test_an_absurd_quantity_goes_to_a_person(employee, submit, work):
    oid = submit(employee, PO.format(po="PO-1", qty="9" * 30))
    work()
    assert [i["kind"] for i in employee.get(f"/orders/{oid}").json()["issues"]] == ["quantity"]


def test_damaged_pictures_go_to_a_person():
    with pytest.raises(ocr.OcrUnavailable):
        ocr.tiff_pages(b"II*\x00\xff\xff\xff\x7f")


# ---- Malware scanner ----
class Scanner:
    """Speaks the ClamAV protocol. Calls a file bad when it contains the word VIRUS."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.address = f"127.0.0.1:{self.server.getsockname()[1]}"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.server.accept()
            except OSError:
                return
            with c, c.makefile("rb") as f:
                assert f.read(10) == b"zINSTREAM\0"
                data = b""
                while size := struct.unpack(">I", f.read(4))[0]:
                    data += f.read(size)
                c.sendall(b"stream: Test-Bad FOUND\0" if b"VIRUS" in data else b"stream: OK\0")


def test_malware_is_refused_and_recorded(employee, admin, monkeypatch):
    scanner = Scanner()
    monkeypatch.setattr(get_settings(), "malware_scanner", scanner.address)
    assert employee.post("/uploads", files={"file": ("a.txt", b"fine " * 50_000)}).status_code == 201
    r = employee.post("/uploads", files={"file": ("bad.txt", b"x" * 70_000 + b"VIRUS")})
    assert r.status_code == 422 and r.json()["code"] == "malware"
    with transaction() as db:
        assert db.query(AuditEvent).filter_by(action="document.refused").one().details["file"] == "bad.txt"
    monkeypatch.setattr(get_settings(), "malware_scanner", "127.0.0.1:1")  # nothing listens there
    monkeypatch.setattr(malware, "TIMEOUT_SECONDS", 1)
    assert (
        employee.post("/uploads", files={"file": ("a.txt", b"fine")}).status_code == 503
    )  # never let through unchecked


# ---- Database login ----
def test_the_application_login_cannot_change_history(monkeypatch, employee):
    owner = engine().url.render_as_string(hide_password=False)
    login = "iop_app_test"
    with engine().begin() as db:
        if not db.scalar(text("select rolcreaterole from pg_roles where rolname = current_user")):
            pytest.skip("The test login can't create other logins")
        db.execute(
            text(
                f"do $$ begin create role {login} login password 'x'; exception when duplicate_object then null; end $$"
            )
        )
    monkeypatch.setenv("IOP_MIGRATION_DATABASE_URL", owner)
    cli.grant_login(login)
    with create_engine(engine().url.set(username=login, password="x")).connect() as db:
        assert db.scalar(text("select count(*) from users")) == 1
        for statement in (
            "update audit_events set action = 'x'", "delete from order_events", "truncate audit_events",
            "alter table audit_events disable trigger all", "drop table users", "create table public.x (id int)",
            "alter table orders disable trigger order_status_guard",
        ):  # fmt: skip
            with pytest.raises(Exception, match="permission denied|must be owner"):
                db.execute(text(statement))
            db.rollback()


def test_many_people_at_once_do_not_block_each_other(employee):
    """More simultaneous requests than database connections, as with 50 open browsers."""
    transport = httpx.ASGITransport(app=app)

    async def go():
        cookies, headers = dict(employee.http.cookies), {"x-csrf-token": employee.csrf}
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver", cookies=cookies) as c:
            with anyio.fail_after(25):
                return await asyncio.gather(*(c.get("/api/v1/notifications", headers=headers) for _ in range(200)))

    assert {r.status_code for r in asyncio.run(go())} == {200}


def test_production_never_runs_on_sample_data(monkeypatch):
    values = {"environment": "production", "cookie_secure": True, "allowed_origins": ["https://orders.example"]}
    with pytest.raises(ValidationError, match="simulated"):
        Settings(**values, business_central_mode="simulated")
    refuse_sample_data()  # nothing to refuse outside production
    monkeypatch.setattr(get_settings(), "environment", "production")
    with pytest.raises(RuntimeError, match="sample data"):
        refuse_sample_data()
    with pytest.raises(SystemExit):
        cli.load_demo_data()
