"""Tests run against a real PostgreSQL database, because locks, triggers and queues depend on it."""

import base64
import itertools
import os

os.environ.update(
    IOP_ENVIRONMENT="test",
    IOP_DATABASE_URL=os.environ.get("IOP_TEST_DATABASE_URL", "postgresql+psycopg://iop:dev@localhost:5432/iop_test"),
    IOP_SECRET_KEY="test-only-" + "x" * 40,
    IOP_MFA_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"k" * 32).decode(),
    IOP_ALLOWED_ORIGINS='["https://testserver"]',
    IOP_COOKIE_SECURE="true",
    IOP_RETRY_DELAYS_SECONDS="[0, 0]",
    IOP_REQUESTS_PER_MINUTE="100000",
)

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import worker
from app.core import security
from app.core.audit import Origin
from app.core.config import get_settings
from app.core.db import engine, transaction
from app.integrations.business_central.simulated import seed
from app.main import app
from app.models import Base, User
from app.services import auth

GOOD = "correct horse battery"
ORIGIN = Origin("test", "test")


@pytest.fixture(scope="session", autouse=True)
def schema():
    assert engine().url.database and "test" in engine().url.database
    with engine().begin() as c:
        c.execute(text("drop schema if exists bc_simulator cascade"))
        c.execute(text("drop schema public cascade"))
        c.execute(text("create schema public"))
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture(autouse=True)
def clean(schema, tmp_path, monkeypatch):
    from app.integrations import storage

    monkeypatch.setattr(get_settings(), "storage_path", tmp_path)
    storage.document_store.cache_clear()
    tables = ", ".join(t.fullname for t in Base.metadata.sorted_tables)
    with engine().begin() as c:
        c.execute(text("set local session_replication_role = replica"))
        c.execute(text(f"truncate {tables} restart identity cascade"))
    with transaction() as db:
        seed(db)


class Person:
    """A signed-in browser."""

    def __init__(self, user_id, username: str, password: str = GOOD):
        self.id, self.username, self.password = user_id, username, password
        self.http = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
        self.csrf, self.secret, self.step = "", b"", ""
        self._used: set[int] = set()

    def _keep(self, r):
        if r.status_code == 200 and "json" in r.headers.get("content-type", "") and "csrf" in r.json():
            self.csrf, self.step = r.json()["csrf"], r.json()["step"]
        return r

    def call(self, method: str, path: str, **kw):
        headers = {"x-csrf-token": self.csrf, **kw.pop("headers", {})}
        return self._keep(self.http.request(method, "/api/v1" + path, headers=headers, **kw))

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, json=None, **kw):
        return self.call("POST", path, json=json, **kw)

    def code(self) -> str:
        """An unused code. Clears the replay marker so tests needn't wait 30 seconds."""
        import time

        with transaction() as db:
            db.execute(text("update mfa_methods set last_used_step = null where user_id = :u"), {"u": self.id})
        return security.totp_at(self.secret, int(time.time()) // 30)

    def sign_in(self, password=None):
        return self.post("/auth/sign-in", {"username": self.username, "password": password or self.password})

    def finish(self):
        """Go through every step that's asked for."""
        while self.step != "done":
            if self.step == "change_password":
                self.password = GOOD
                r = self.post("/auth/password", {"new_password": GOOD})
            elif self.step == "mfa_setup":
                self.secret = base64.b32decode(self.post("/auth/mfa/setup").json()["secret"])
                r = self.post("/auth/mfa/confirm", {"code": self.code()})
            else:
                r = self.post("/auth/mfa/verify", {"code": self.code()})
            assert r.status_code == 200, r.text
        return self


_n = itertools.count(1)


@pytest.fixture
def person():
    def make(role: str = "employee", name: str | None = None, signed_in: bool = True) -> Person:
        n = next(_n)
        with transaction() as db:
            user = User(username=name or f"user{n}", full_name=f"Sample Person{n}", role=role)
            db.add(user)
            db.flush()
            temporary = auth.set_temporary_password(db, user)
            made = Person(user.id, user.username, temporary)
        if signed_in:
            assert made.sign_in().status_code == 200
            made.finish()
        return made

    return make


@pytest.fixture
def admin(person):
    return person("master_admin")


@pytest.fixture
def employee(person):
    return person()


PO = """PO Number: {po}
Customer: Northwind Sample Events
Ship To: 200 Sample Street, Springfield, IL 62701

Item No | Description | Color | Size | Qty | Unit Price
DEMO-1001 | Classic Cotton T-Shirt | Navy | L | {qty} | 6.40
DEMO-1001 | Classic Cotton T-Shirt | Navy | XL | 12 | 6.40
"""


@pytest.fixture
def submit():
    def send(who: Person, content: str | bytes | None = None, *, name="po.txt", po="PO-7001", qty=24, **item):
        data = content if content is not None else PO.format(po=po, qty=qty)
        up = who.post("/uploads", files={"file": (name, data)})
        assert up.status_code == 201, up.text
        body = {"document_id": up.json()["id"], "customer_email": "orders@northwind.example", **item}
        key = f"key-{up.json()['id']}"
        r = who.post("/submissions", {"items": [body]}, headers={"idempotency-key": key})
        assert r.status_code == 201, r.text
        return r.json()["orders"][0]["id"]

    return send


@pytest.fixture
def work():
    def run():
        while worker.run_one():
            pass

    return run
