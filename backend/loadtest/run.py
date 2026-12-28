"""Load test on one computer: simulated employees, simulated Microsoft services, the real application.

    createdb iop_load --owner iop
    export IOP_DATABASE_URL=postgresql+psycopg://iop:dev@localhost:5432/iop_load
    uv run python -m loadtest.run --users 50 --pos 1000 --minutes 10 --history 250000

It erases that database. It starts everything it needs and stops it afterwards. See docs/load-test.md.
"""

import argparse
import asyncio
import base64
import io
import json
import os
import random
import secrets
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

os.environ.update(
    IOP_ENVIRONMENT="test",
    IOP_SECRET_KEY=secrets.token_urlsafe(48),
    IOP_MFA_ENCRYPTION_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    IOP_ALLOWED_ORIGINS='["http://127.0.0.1:8898"]',
    IOP_COOKIE_SECURE="false",
    IOP_STORAGE_PATH="var/load-test",
    IOP_BUSINESS_CENTRAL_MODE="sandbox",
    IOP_BC_ENVIRONMENT="Load-Sandbox",
    IOP_BC_COMPANY="Load",
    IOP_BC_VENDOR_BY_CATEGORY='{"TEES": "IID", "PENS": "USPP"}',
    IOP_ENTRA_TENANT_ID="load",
    IOP_ENTRA_CLIENT_ID="load",
    IOP_ENTRA_CLIENT_SECRET="load",  # noqa: S106
    IOP_OCR_MODE="azure_standard",
    IOP_OCR_ENDPOINT="https://ocr.example",
    IOP_OCR_KEY="load",
    IOP_AI_MODE="azure_openai",
    IOP_AI_ENDPOINT="https://ai.example",
    IOP_AI_KEY="load",
    IOP_AI_DEPLOYMENT="load",
    IOP_POWER_AUTOMATE_URL="https://flow.example/x",
)

import httpx
from alembic import command
from alembic.config import Config
from reportlab.pdfgen import canvas
from sqlalchemy import text

from app.core import security
from app.core.db import engine, transaction
from app.models import MfaMethod, User, UserCredential

from .services import COLORS, CUSTOMERS, ITEMS, SIZES

API, SERVICES, PASSWORD = "http://127.0.0.1:8898/api/v1", "http://127.0.0.1:8899", secrets.token_urlsafe(16)
times: dict[str, list[float]] = defaultdict(list)
problems: Counter[str] = Counter()
asked_again: Counter[str] = Counter()
stop = asyncio.Event()


# ---- Test data ----
def prepare(users: int, history: int) -> list[tuple[str, bytes, str]]:
    """A fresh database with accounts, and optionally past orders spread over a year."""
    name = engine().url.database or ""
    if "load" not in name:
        sys.exit("IOP_DATABASE_URL must name a database for load tests, such as iop_load.")
    with engine().begin() as c:
        c.execute(text("drop schema if exists bc_simulator cascade"))
        c.execute(text("drop schema public cascade"))
        c.execute(text("create schema public"))
    command.upgrade(Config("alembic.ini"), "head")
    people, hashed = [], security.hash_password(PASSWORD)
    with transaction() as db:
        for n in range(users):
            role = "employee" if n % 10 else "admin"
            user = User(username=f"load{n}", full_name=f"Load Person{n}", role=role, status="active")
            db.add(user)
            db.flush()
            secret = security.new_totp_secret()
            db.add(UserCredential(user=user, password_hash=hashed, must_change=False, changed_at=user.created_at))
            sealed = security.encrypt(secret, str(user.id))
            db.add(MfaMethod(user=user, secret_encrypted=sealed, confirmed_at=user.created_at))
            people.append((user.username, secret, role))
        if history:
            for statement in HISTORY.replace(":n", str(history)).split(";\n"):
                db.connection().exec_driver_sql(statement.replace("%", "%%"))
    if history:
        with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text("vacuum analyze"))
    return people


HISTORY = """
create temp table h on commit drop as
select i, gen_random_uuid() as oid, gen_random_uuid() as did, gen_random_uuid() as bid,
  (select array_agg(id order by username) from users) as people,
  now() - interval '1 day' - random() * interval '364 days' as at,
  case when random() < 0.94 then 'completed' when random() < 0.7 then 'cancelled' else 'duplicate' end as status,
  random() < 0.15 as asked
from generate_series(1, :n) i;
insert into batches (id, reference, submitted_by, idempotency_key, source, created_at)
  select bid, 'BAT-H-' || i, people[1 + i % cardinality(people)], 'history-' || i, 'web', at from h;
insert into documents (id, uploaded_by, filename, extension, size, sha256, storage_key, created_at)
  select did, people[1 + i % cardinality(people)], 'history-' || i || '.pdf', 'pdf', 1000, md5(i::text), oid::text, at
  from h;
insert into orders (id, reference, batch_id, document_id, submitted_by, owner_id, source, status, status_changed_at,
  priority, customer_email, instructions, vendor, extraction, interpretation, po_number, po_number_normalized,
  customer_no, customer_name, so_number, order_value, pages, reviewed, attempts, retried, can_retry, processing_ms, created_at,
  completed_at)
  select oid, 'SUB-H-' || i, bid, did, people[1 + i % cardinality(people)], people[1 + i % cardinality(people)], 'web',
  status, at + interval '1 minute', 0, 'orders@customer.example', '', case i % 2 when 0 then 'IID' else 'USPP' end,
  jsonb_build_object('text', (select string_agg(md5(i::text || g), ' ') from generate_series(1, 40) g), 'pages', 1),
  '{}', 'H-' || i, 'H' || i, 'C' || lpad((i % 80)::text, 3, '0'), 'Sample Customer ' || i % 80,
  case when status = 'completed' then 'H-SO' || i end, 100 + i % 900, 1, asked, 0, 0, false, 20000 + i % 40000, at,
  at + interval '1 minute' from h;
insert into order_lines (id, order_id, line_no, raw_code, raw_description, raw_color, raw_size, imprint, quantity,
  item_no, item_description, item_source, bc_unit_price)
  select gen_random_uuid(), oid, l, '', '', '', '', '', 12, 'ITEM-' || (i + l) % 100, 'Sample Product', 'exact', 5
  from h, generate_series(1, 2) l;
insert into order_events (order_id, at, from_status, to_status, reason, attempt)
  select oid, at + s.n * interval '5 seconds', s.f, s.t, '', 0 from h, (values (1, 'submitted', 'queued'),
  (2, 'queued', 'processing'), (3, 'processing', 'extracting'), (4, 'extracting', 'validating'),
  (5, 'validating', 'creating_so'), (6, 'creating_so', 'completed')) s(n, f, t);
insert into order_events (order_id, at, actor_id, from_status, to_status, reason, attempt)
  select oid, at + interval '22 seconds', case s.f when 'needs_review' then people[1 + i % cardinality(people)] end,
  s.f, s.t, '', 0 from h, (values ('validating', 'needs_review'), ('needs_review', 'validating')) s(f, t) where asked;
insert into order_issues (id, order_id, kind, message, created_at, resolved_at)
  select gen_random_uuid(), oid, case i % 3 when 0 then 'variant' when 1 then 'item' else 'price' end, '', at, at
  from h where asked;
insert into audit_events (at, actor_id, action, target_type, target_id, details)
  select at, people[1 + i % cardinality(people)], 'orders.submitted', 'batch', bid::text, '{"count": 1}' from h;
insert into notifications (id, user_id, order_id, kind, text, created_at, read_at)
  select gen_random_uuid(), people[1 + i % cardinality(people)], oid, 'completed', 'A Sales Order was created.', at, at
  from h
"""


class Po:
    """One purchase order, and what must come out of it."""

    def __init__(self, n: int, duplicate_of: "Po | None" = None):
        r = random.random()
        self.customer = duplicate_of.customer if duplicate_of else random.choice(CUSTOMERS)
        self.number = duplicate_of.number if duplicate_of else f"LT-{100000 + n}"
        self.duplicate = duplicate_of is not None
        same_vendor = [i for i in ITEMS if i["itemCategoryCode"] == ("TEES", "PENS")[n % 2]]
        items = random.sample(same_vendor, random.choice([1, 2, 3, 6]))
        # Sent again, a PO says the same, so either copy may be the one that becomes the Sales Order.
        # One in ten has a color that Business Central doesn't know, so a person must answer.
        self.unclear = duplicate_of.unclear if duplicate_of else n % 10 == 0
        self.lines = [[i, random.choice(COLORS), random.choice(SIZES), random.randint(1, 60) * 12] for i in items]
        if duplicate_of:
            self.lines = duplicate_of.lines
        rows = [
            [
                i["number"],
                i["displayName"],
                "Midnight" if self.unclear and k == 0 else c,
                s,
                str(q),
                f"{i['unitPrice']:.2f}",
            ]
            for k, (i, c, s, q) in enumerate(self.lines)
        ]
        head = [f"PO Number: {self.number}", f"Customer: {self.customer['displayName']}",
                "Ship To: 200 Sample Street, Springfield, IL 62701", ""]  # fmt: skip
        table = [["Item No", "Description", "Color", "Size", "Qty", "Unit Price"], *rows]
        words = [*head, *(" | ".join(row) for row in table)]
        self.kind = "txt" if r < 0.3 else "pdf" if r < 0.85 else "scan"
        self.name = f"{self.number}-{n}.{'txt' if self.kind == 'txt' else 'pdf'}"
        self.data = "\n".join(words).encode() if self.kind == "txt" else self._pdf(head, table, words)

    def _pdf(self, head: list[str], table: list[list[str]], words: list[str]) -> bytes:
        out = io.BytesIO()
        page = canvas.Canvas(out)
        if self.kind == "scan":
            page.setSubject("~".join(words))
            for x in range(60):  # a picture of about 300 KB in place of the words
                page.drawInlineImage(_NOISE, x * 5, 0, 5, 800)
        else:
            for y, line in enumerate(head):
                page.drawString(40, 780 - y * 16, line)
            for y, row in enumerate(table):
                for x, cell in zip((40, 120, 270, 350, 410, 470), row, strict=True):
                    page.drawString(x, 700 - y * 16, cell)
        page.save()
        return out.getvalue()


def _noise():
    from PIL import Image

    return Image.frombytes("RGB", (40, 42), os.urandom(40 * 42 * 3))


_NOISE = _noise()


# ---- Simulated employees ----
class Person:
    def __init__(self, username: str, secret: bytes, role: str):
        self.username, self.secret, self.role, self.csrf = username, secret, role, ""
        self.http = httpx.AsyncClient(timeout=60)
        self.todo: list[Po] = []

    async def call(self, label: str, method: str, path: str, *, background: bool = False, **options):
        headers = {"x-csrf-token": self.csrf, **options.pop("headers", {})}
        if background:
            headers["x-background"] = "1"
        started = time.perf_counter()
        try:
            r = await self.http.request(method, API + path, headers=headers, **options)
        except httpx.HTTPError as exc:
            problems[f"{label}: {type(exc).__name__}"] += 1
            return None
        times[label].append(time.perf_counter() - started)
        if r.status_code == 503 and r.json().get("code") == "bc_unavailable":
            asked_again[label] += 1  # a simulated fault: the person sees "try again", and does
            return None
        if r.status_code >= 400:
            problems[f"{label}: {r.status_code}"] += 1
            return None
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else True

    async def sign_in(self) -> None:
        body = {"username": self.username, "password": PASSWORD}
        state = await self.call("Sign in: password", "POST", "/auth/sign-in", json=body)
        assert state, "Sign-in failed"
        self.csrf = state["csrf"]
        code = security.totp_at(self.secret, int(time.time()) // 30)
        state = await self.call("Sign in: code", "POST", "/auth/mfa/verify", json={"code": code})
        assert state, "Code refused"
        self.csrf = state["csrf"]

    async def every(self, seconds: float, label: str, path: str) -> None:
        """What an open page does by itself."""
        await asyncio.sleep(random.uniform(0, seconds))
        while not stop.is_set():
            await self.call(label, "GET", path, background=True)
            await asyncio.sleep(seconds)

    async def browse(self) -> None:
        today, all_ = date.today(), self.role == "admin"
        week, month = today - timedelta(days=6), today - timedelta(days=29)
        year = today - timedelta(days=364)
        pages = [
            ("Dashboard, today", "/dashboard"),
            ("Order list, 7 days", f"/orders?start={week}&end={today}&limit=25"),
            ("Search, 1 year", f"/orders?start={year}&end={today}&q=H-{random.randint(1000, 9999)}&limit=25"),
            ("Trend, 14 days", "/trend?interval=day&count=14"),
            ("My performance, 30 days", f"/performance/mine?start={month}&end={today}"),
            ("My activity", "/activity/mine"),
            ("My profile", "/profile/mine"),
        ]
        if all_:
            pages += [
                ("Reports, 30 days", f"/reports?start={month}&end={today}"),
                ("Reports, 1 year", f"/reports?start={year}&end={today}"),
                ("Team performance, 30 days", f"/performance/all?start={month}&end={today}"),
                ("User list", "/users"),
                ("People cards", "/people/recent"),
                ("Activity log", f"/activity?start={month}&end={today}"),
            ]
        while not stop.is_set():
            await asyncio.sleep(random.uniform(4, 12))
            label, path = random.choice(pages)
            await self.call(label, "GET", path)

    async def submit(self, minutes: float) -> None:
        """Uploads in batches of up to 10, spread over the given time."""
        batches = [self.todo[i : i + 10] for i in range(0, len(self.todo), 10)]
        for batch in batches:
            await asyncio.sleep(random.uniform(0, 2 * minutes * 60 / len(batches)))
            items = []
            for po in batch:
                up = await self.call("Upload a file", "POST", "/uploads", files={"file": (po.name, po.data)})
                if up:
                    items.append({"document_id": up["id"], "customer_email": po.customer["email"]})
            headers = {"idempotency-key": secrets.token_hex(12)}
            await self.call("Submit a batch", "POST", "/submissions", json={"items": items}, headers=headers)

    async def review(self) -> None:
        """Answers open questions the way an employee would."""
        while not stop.is_set():
            await asyncio.sleep(random.uniform(5, 10))
            mine = f"/orders?start={date.today() - timedelta(days=1)}&status=needs_review&limit=25"
            for row in ((await self.call("Exceptions list", "GET", mine)) or {"orders": []})["orders"]:
                if row["owner"].replace("Load Person", "load") != self.username:
                    continue
                o = await self.call("Order page", "GET", f"/orders/{row['id']}")
                if not o or o["status"] != "needs_review":
                    continue
                kinds = {i["kind"] for i in o["issues"]}
                if kinds == {"variant"}:
                    lines = [
                        {"line_no": i["line_no"], "variant_code": f"NAV-{o['lines'][i['line_no'] - 1]['raw_size']}"}
                        for i in o["issues"]
                    ]
                    await self.call("Answer a question", "POST", f"/orders/{o['id']}/resume", json={"lines": lines})
                elif "duplicate" in kinds:
                    await self.call("Confirm a duplicate", "POST", f"/orders/{o['id']}/confirm-duplicate")
                else:
                    problems[f"Unexpected question: {sorted(kinds)}"] += 1


# ---- The run ----
def start(processes: int, workers: int) -> list[subprocess.Popen]:
    log = Path("var/load-test.log").open("w")

    def run(*args: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-m", *args], stdout=log, stderr=log)

    serve = ("--host", "127.0.0.1", "--no-access-log", "--log-level", "warning", "--timeout-keep-alive", "75")
    running = [run("uvicorn", "loadtest.services:app", "--port", "8899", *serve)]
    running.append(run("uvicorn", "loadtest.target:app", "--port", "8898", "--workers", str(processes), *serve))
    return running + [run("loadtest.target") for _ in range(workers)]


def waiting() -> tuple[int, int]:
    with transaction() as db:
        return db.execute(
            text(
                "select count(*) filter (where status not in ('completed','duplicate','cancelled','failed')), count(*) "
                "from orders where reference not like 'SUB-H-%'"
            )
        ).one()


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--pos", type=int, default=1000)
    parser.add_argument("--minutes", type=float, default=10, help="time over which the POs are submitted")
    parser.add_argument("--history", type=int, default=0, help="past orders already in the database")
    parser.add_argument("--api-processes", type=int, default=1)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--limit-minutes", type=float, default=60)
    a = parser.parse_args()
    random.seed(1)
    Path("var").mkdir(exist_ok=True)
    print(f"Preparing {a.users} accounts and {a.history:,} past orders...", flush=True)
    people = [Person(*p) for p in prepare(a.users, a.history)]
    pos = [Po(n) for n in range(a.pos)]
    pos += [Po(a.pos + n, duplicate_of=random.choice(pos)) for n in range(a.pos // 33)]
    for n, po in enumerate(pos):
        people[n % len(people)].todo.append(po)
    engine().dispose()
    running = start(a.api_processes, a.workers)
    try:
        await run(a, people, pos)
    finally:
        for p in running:
            p.terminate()
        for p in running:
            p.wait(60)


async def run(a: argparse.Namespace, people: list[Person], pos: list[Po]) -> None:
    async with httpx.AsyncClient() as c:
        for _ in range(120):
            try:
                await c.get(API.replace("/api/v1", "/health/ready"))
                break
            except httpx.HTTPError:
                await asyncio.sleep(0.5)
    await asyncio.gather(*(p.sign_in() for p in people))
    print(f"{len(people)} people signed in at the same moment.", flush=True)
    began = time.time()
    open_pages = [asyncio.create_task(t) for p in people for t in (
        p.every(5, "Notifications (automatic)", "/notifications"),
        p.every(4, "Order list, today (automatic)", "/orders?limit=25"),
        p.browse(), p.review(),
    )]  # fmt: skip
    uploads = asyncio.gather(*(p.submit(a.minutes) for p in people))
    peak = 0
    while True:
        await asyncio.sleep(5)
        left, seen = await asyncio.to_thread(waiting)
        peak = max(peak, left)
        minute = (time.time() - began) / 60
        if int(minute * 60) % 60 < 5:
            print(f"  {minute:4.1f} min: {seen} submitted, {left} unfinished", flush=True)
        if (uploads.done() and left == 0) or minute > a.limit_minutes:
            break
    await uploads
    finished = (time.time() - began) / 60
    await asyncio.sleep(5)
    stop.set()
    await asyncio.gather(*open_pages)
    async with httpx.AsyncClient() as c:
        services = (await c.get(SERVICES + "/report")).json()
    show(a, pos, services, finished, peak)


def _code(variant_id: str) -> str:
    color, size = variant_id.split("/")[1].split("-")
    return f"{color[:3].upper()}-{size}"


def _ms(values: list[float], share: float) -> int:
    return round(sorted(values)[min(len(values) - 1, int(len(values) * share))] * 1000)


def show(a: argparse.Namespace, pos: list[Po], services: dict, finished: float, peak: int) -> None:
    print(f"\n{'Request':34}{'count':>8}{'half within':>13}{'95% within':>12}{'slowest':>10}")
    for label, v in sorted(times.items()):
        print(f"{label:34}{len(v):>8}{_ms(v, 0.5):>10} ms{_ms(v, 0.95):>9} ms{_ms(v, 1):>7} ms")
    everything = [x for v in times.values() for x in v]
    print(
        f"{'All':34}{len(everything):>8}{_ms(everything, 0.5):>10} ms{_ms(everything, 0.95):>9} ms{_ms(everything, 1):>7} ms"
    )
    with transaction() as db:
        rows = db.execute(
            text(
                "select status, count(*), avg(extract(epoch from completed_at - created_at)), "
                "percentile_cont(0.95) within group (order by extract(epoch from completed_at - created_at)) "
                "from orders where reference not like 'SUB-H-%' group by status"
            )
        ).all()
        retried = db.scalar(
            text(
                "select count(*) from order_events where to_status = 'queued' and from_status in ('extracting','validating') and order_id in (select id from orders where reference not like 'SUB-H-%')"
            )
        )
    print(f"\nFinished {finished:.1f} minutes after the first upload. Most unfinished at once: {peak}.")
    for status, count, mean, p95 in rows:
        more = f", on average {mean:.0f} s after submission, 95% within {p95:.0f} s" if mean else ""
        print(f"  {status}: {count}{more}")
    print(f"  Automatic retries: {retried}. Simulated services: {json.dumps(services['stats'])}")

    # Exactly one Sales Order for each PO, with the right lines.
    expected = {po.number: po for po in pos if not po.duplicate}
    created = Counter(o["externalDocumentNumber"] for o in services["orders"])
    wrong = 0
    for order in services["orders"]:
        po = expected[order["externalDocumentNumber"]]
        want = sorted(
            (i["number"], f"{'NAV' if po.unclear and k == 0 else c[:3].upper()}-{s}", q)
            for k, (i, c, s, q) in enumerate(po.lines)
        )
        got = sorted(
            (x["lineObjectNumber"], _code(x["itemVariantId"]), x["quantity"])
            for x in order["salesOrderLines"] if x["lineType"] == "Item"
        )  # fmt: skip
        right_customer = order["customerNumber"] == po.customer["number"]
        wrong += got != want or not right_customer or order["status"] != "Draft"
    missing, double = set(expected) - set(created), [k for k, n in created.items() if n > 1]
    print(f"\nPOs: {len(expected)} plus {len(pos) - len(expected)} deliberate duplicates")
    print(
        f"Sales Orders: {len(services['orders'])}. Missing: {len(missing)}. Created twice: {len(double)}. Wrong contents: {wrong}"
    )
    print(f"Asked to try again after a simulated Business Central fault: {asked_again.total()}")
    print(f"Failed requests: {dict(problems) or 'none'}")
    ok = not missing and not double and not wrong and not problems
    print("RESULT:", "passed" if ok else "FAILED")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
