"""The whole workflow against simulated Microsoft services. No test reaches the network."""

import base64
import io
import json
import logging
import re
import struct
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import ValidationError
from pypdf import PdfReader
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.db import transaction
from app.core.logs import configure
from app.engine import reading
from app.integrations import business_central as bc_module
from app.integrations import entra, http, ocr, power_automate
from app.integrations.business_central.address import split_address
from app.integrations.business_central.sandbox import SandboxBusinessCentral
from app.models import Order, OutgoingEvent

from .conftest import PO

FLOW = "https://prod-01.eastus.logic.azure.com/workflows/abc/triggers/manual/paths/invoke?sig=flow-secret"
ON = {
    "business_central_mode": "sandbox", "bc_environment": "Sandbox-Test", "bc_company": "Demo Company",
    "bc_vendor_by_category": {"TEES": "IID"},
    "entra_tenant_id": "tenant-1", "entra_client_id": "app-1", "entra_client_secret": "entra-secret",
    "ocr_mode": "azure_free", "ocr_endpoint": "https://demo.cognitiveservices.azure.com", "ocr_key": "ocr-secret",
    "ai_mode": "azure_openai", "ai_endpoint": "https://demo.openai.azure.com", "ai_key": "ai-secret",
    "ai_deployment": "po-reader", "power_automate_url": FLOW,
}  # fmt: skip
SECRETS = ("entra-secret", "ocr-secret", "ai-secret", "flow-secret", "token-")


def answer(**changes):
    """What a language model returns for the sample PO."""
    line = {
        "code": "TEE-1", "description": "Classic Cotton T-Shirt", "color": "Navy", "size": "L", "quantity": "24",
        "unit_price": "6.40", "line_total": None, "imprint": None,
    }  # fmt: skip
    return {
        "po_number": "PO-7001", "customer_name": "Northwind Sample Events", "account_number": None,
        "requested_delivery": None, "ship_to": "200 Sample Street, Springfield, IL 62701", "subtotal": None,
        "imprints": [], "lines": [line], **changes,
    }  # fmt: skip


SCAN = """PO-7001 from Northwind Sample Events
Deliver to
200 Sample Street
Springfield, IL 62701
TEE-1  Classic Cotton T-Shirt  Navy L  24  6.40"""


class Microsoft:
    """Simulated Entra ID, Document Intelligence, Azure OpenAI, Business Central and Power Automate."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.pages_read: list[int] = []
        self.content, self.words, self.tables = SCAN, [], []
        self.ai = answer()
        self.finish, self.refusal = "stop", None
        self.orders: list[dict] = []
        self.invoices: list[dict] = []
        self.events: list[dict] = []
        self.fail: list = []  # (part of the address, what to do), used once each
        self.environments = [{"name": "Sandbox-Test", "type": "Sandbox"}, {"name": "Production", "type": "Production"}]
        self.items = [
            {"number": "TEE-1", "displayName": "Classic Cotton T-Shirt", "itemCategoryCode": "TEES", "unitPrice": 6.4,
             "baseUnitOfMeasureCode": "PCS", "blocked": False},
        ]  # fmt: skip
        self.variants = [
            {"id": "v-l", "itemNumber": "TEE-1", "code": "NVY-L", "description": "Navy / L"},
            {"id": "v-xl", "itemNumber": "TEE-1", "code": "NVY-XL", "description": "Navy / XL"},
        ]

    def count(self, part: str, method: str = "") -> int:
        return sum(part in url and method in ("", m) for m, url in self.calls)

    def __call__(self, r: httpx.Request) -> httpx.Response:
        url = str(r.url)
        self.calls.append((r.method, url))
        for n, (part, action) in enumerate(self.fail):
            if part in f"{r.method} {url}":
                del self.fail[n]
                if isinstance(action, httpx.Response):
                    return action
                if action == "lost after saving":
                    self.route(r, url)
                raise httpx.ReadTimeout("", request=r)
        return self.route(r, url)

    def route(self, r: httpx.Request, url: str) -> httpx.Response:
        host, path = r.url.host, r.url.path
        if host == "login.microsoftonline.com":
            form = parse_qs(r.content.decode())
            assert form["client_secret"] == ["entra-secret"] and path.startswith("/tenant-1/")
            return httpx.Response(200, json={"access_token": "token-" + form["scope"][0], "expires_in": 3599})
        if host == "demo.cognitiveservices.azure.com":
            assert r.headers["ocp-apim-subscription-key"] == "ocr-secret"
            return self.ocr(r, path)
        if host == "demo.openai.azure.com":
            assert r.headers["api-key"] == "ai-secret"
            if path.endswith("/models"):
                return httpx.Response(200, json={"data": []})
            body = json.loads(r.content)
            assert body["model"] == "po-reader" and body["response_format"]["json_schema"]["strict"] is True
            message = {"content": json.dumps(self.ai), "refusal": self.refusal}
            return httpx.Response(200, json={"choices": [{"finish_reason": self.finish, "message": message}]})
        if host == "api.businesscentral.dynamics.com":
            assert r.headers["authorization"] == "Bearer token-" + entra.BUSINESS_CENTRAL
            return self.bc(r, path)
        if url == FLOW:
            assert r.headers["authorization"] == "Bearer token-https://service.flow.microsoft.com//.default"
            self.events.append(json.loads(r.content))
            return httpx.Response(202)
        raise AssertionError(f"Unexpected call: {r.method} {url}")

    def ocr(self, r, path):
        if r.method == "POST":
            data = base64.b64decode(json.loads(r.content)["base64Source"])
            pages = len(PdfReader(io.BytesIO(data)).pages) if data.startswith(b"%PDF") else 1
            self.pages_read.append(pages)
            where = f"https://demo.cognitiveservices.azure.com/results/{pages}"
            return httpx.Response(202, headers={"operation-location": where, "retry-after": "1"})
        if "/results/" not in path:
            return httpx.Response(200, json={})
        # The free plan reads two pages and says nothing about the rest.
        pages = [{"words": self.words if n == 0 else []} for n in range(min(2, int(path[-1])))]
        result = {"content": self.content, "pages": pages, "tables": self.tables}
        return httpx.Response(200, json={"status": "succeeded", "analyzeResult": result})

    def bc(self, r, path):
        if path == "/environments/v1.2":
            return httpx.Response(200, json={"value": self.environments})
        root = "/v2.0/tenant-1/Sandbox-Test/api/v2.0/companies"
        if path == root:
            return httpx.Response(200, json={"value": [{"id": "c-1", "name": "Demo Company"}]})
        entity = path.removeprefix(root + "(c-1)/")
        assert entity != path, path
        if r.method == "POST":
            assert entity == "salesOrders"
            return self.create(json.loads(r.content))
        assert r.method == "GET"
        where = r.url.params["$filter"]
        rows = {
            "customers": [{"number": "C1", "displayName": "Northwind Sample Events", "email": "orders@northwind.example"}],
            "items": self.items, "itemVariants": self.variants, "salesOrders": self.orders,
            "salesInvoices": self.invoices,
        }[entity]  # fmt: skip
        for field, value in re.findall(r"(\w+) eq '((?:[^']|'')*)'", where):
            if field != "email" or " or " not in where:
                rows = [x for x in rows if x[field] == value.replace("''", "'")]
        return httpx.Response(200, json={"value": rows})

    def create(self, body):
        known = {
            "customerNumber", "externalDocumentNumber", "shipToName", "shipToContact", "shipToAddressLine1",
            "shipToAddressLine2", "shipToCity", "shipToState", "shipToPostCode", "requestedDeliveryDate", "salesOrderLines",
        }  # fmt: skip
        assert set(body) <= known
        lines = [{"itemVariantId": None, **x} for x in body["salesOrderLines"]]
        total = sum(x["quantity"] * x["unitPrice"] for x in lines if x["lineType"] == "Item")
        number = f"SO-{len(self.orders) + 1:03d}"
        body["externalDocumentNumber"] = body["externalDocumentNumber"].upper()  # a Code field
        order = body | {"number": number, "status": "Draft", "salesOrderLines": lines, "totalAmountExcludingTax": total}
        self.orders.append(order)
        return httpx.Response(201, json=order)


@pytest.fixture
def ms(monkeypatch):
    fake = Microsoft()
    settings = Settings(**ON)
    for name in ON:
        monkeypatch.setattr(get_settings(), name, getattr(settings, name))
    monkeypatch.setattr(http, "transport", httpx.MockTransport(fake))
    monkeypatch.setattr(ocr, "time", SimpleNamespace(sleep=lambda s: None, monotonic=lambda: 0.0))
    for f in (http._client.cache_clear, bc_module.business_central.cache_clear, entra.forget):
        f()
    yield fake
    http._client.cache_clear()
    bc_module.business_central.cache_clear()
    entra.forget()


def scan(pages=1, words=()):
    from PIL import Image

    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=letter)
    for n in range(pages):
        if n < len(words):
            page.drawString(40, 700, words[n])
        else:
            page.drawImage(ImageReader(Image.new("RGB", (60, 80), (n * 9, 200, 200))), 0, 0, 600, 780)
        page.showPage()
    page.save()
    return out.getvalue()


def get(who, oid):
    return who.get(f"/orders/{oid}").json()


def send_events():
    while power_automate.send_next():
        pass


def test_scan_to_open_sales_order_and_alert(ms, employee, submit, work, caplog):
    configure()
    caplog.set_level(logging.DEBUG)
    oid = submit(employee, scan(), name="scan.pdf")
    work()
    o = get(employee, oid)
    assert o["status"] == "completed", (o["issues"], o["failure_message"])
    assert (o["so_number"], o["customer_no"], o["vendor"], float(o["order_value"])) == ("SO-001", "C1", "IID", 153.6)
    assert "sandbox-test" in o["so_url"].lower() and "SO-001" in o["so_url"]
    (so,) = ms.orders
    assert (so["shipToAddressLine1"], so["shipToCity"], so["shipToState"], so["shipToPostCode"]) == (
        "200 Sample Street", "Springfield", "IL", "62701",
    )  # fmt: skip
    note, line = so["salesOrderLines"]
    assert note["description"] == f"Order Intake {o['reference']} submitted by {employee.username}"
    assert (line["lineObjectNumber"], line["itemVariantId"], line["quantity"], line["unitPrice"]) == (
        "TEE-1",
        "v-l",
        24,
        6.4,
    )
    send_events()
    (event,) = ms.events
    assert (event["event"], event["sales_order"], event["submission"]) == ("completed", "SO-001", o["reference"])
    assert "200 Sample Street" not in json.dumps(event) and "@" not in json.dumps(event)
    assert not [s for s in SECRETS if s in caplog.text]


def test_every_page_of_a_long_scan_is_read_on_the_free_plan(ms, employee, submit, work):
    submit(employee, scan(5), name="long.pdf")
    work()
    assert ms.pages_read == [2, 2, 1]


def test_a_scanned_page_among_normal_pages_is_not_lost(ms, employee, submit, work):
    submit(employee, scan(2, ["PO Number: 55"]), name="mixed.pdf")
    work()
    assert ms.pages_read == [2]


def tiff(pages):
    data = b"II*\x00" + struct.pack("<I", 8)
    for n in range(pages):
        after = 8 + (n + 1) * 18
        data += struct.pack("<H", 1) + b"\x00" * 12 + struct.pack("<I", after if n < pages - 1 else 0)
    return data


@pytest.mark.parametrize(
    ("data", "name", "words"),
    [
        (scan(11), "a.pdf", "11 pages"),
        (tiff(3), "a.tif", "3 pages"),
        (b"\xff\xd8\xff" + b"0" * 4_200_000, "a.jpg", "4 MB"),
    ],
)
def test_scans_beyond_the_free_plan_go_to_a_person(ms, employee, submit, work, data, name, words):
    oid = submit(employee, data, name=name)
    work()
    o = get(employee, oid)
    assert o["status"] == "needs_review" and words in o["issues"][0]["message"] and ms.pages_read == []


def test_used_up_free_pages_go_to_a_person_and_a_busy_service_is_tried_again(ms, employee, submit, work):
    ms.fail = [("POST https://demo.cog", httpx.Response(429, headers={"retry-after": "2"}))]
    a = submit(employee, scan(), name="a.pdf")
    work()
    assert get(employee, a)["status"] == "completed"
    ms.fail = [("POST https://demo.cog", httpx.Response(403, json={"error": {"code": "403", "message": "quota"}}))]
    b = submit(employee, scan(2), name="b.pdf")
    work()
    assert "used up" in get(employee, b)["issues"][0]["message"]


def test_pages_are_not_read_again_when_the_next_step_fails(ms, employee, submit, work):
    ms.fail = [("chat/completions", "lost")]
    oid = submit(employee, scan(), name="a.pdf")
    work()
    assert get(employee, oid)["status"] == "completed" and ms.pages_read == [1]


def test_invented_values_are_removed(ms, employee, submit, work):
    line = answer()["lines"][0] | {"code": "TEE-9", "quantity": "240", "color": "Teal"}
    ms.ai = answer(po_number="PO-9999", lines=[line], ship_to="1 Invented Road, Springfield, IL 62701")
    oid = submit(employee, scan(), name="a.pdf")
    work()
    o = get(employee, oid)
    assert o["status"] == "needs_review" and ms.orders == []
    assert {"po_number", "item", "quantity", "shipping"} <= {i["kind"] for i in o["issues"]}
    x = o["lines"][0]
    assert (o["po_number"], x["raw_code"], x["raw_color"], x["quantity"], x["raw_size"]) == (None, "", "", None, "L")


@pytest.mark.parametrize("case", ["cut off", "refused", "filtered"])
def test_fixed_rules_take_over_when_the_model_has_no_answer(ms, employee, submit, work, case):
    ms.ai = answer(lines=[])
    if case == "cut off":
        ms.finish = "length"
    elif case == "refused":
        ms.refusal = "I can't help with that."
    else:
        ms.fail = [
            ("chat/completions", httpx.Response(400, json={"error": {"code": "content_filter", "message": "x"}}))
        ]
    oid = submit(employee, PO.format(po="PO-7001", qty=24).replace("DEMO-1001", "TEE-1"))
    work()
    o = get(employee, oid)
    assert o["status"] == "completed" and len(o["lines"]) == 2


@pytest.mark.parametrize(
    ("words", "changes", "content", "says"),
    [
        ([{"content": "24", "confidence": 0.5}], {}, SCAN, "24 is hard to read"),
        ([{"content": "PO-7001", "confidence": 0.5}], {}, SCAN, "PO-7001” is hard to read"),
        ([{"content": "TEE-1", "confidence": 0.5}], {}, SCAN, "TEE-1” is hard to read"),
        ([], {"subtotal": "253.60"}, SCAN + "\nSubtotal 253.60", "The lines add up to $153.60"),
        ([], {}, SCAN.replace("  24  ", "\n24\n"), "isn’t next to its item"),
    ],
)
def test_doubtful_values_are_checked_by_a_person(ms, employee, submit, work, words, changes, content, says):
    ms.words, ms.content, ms.ai = words, content, answer(**changes)
    oid = submit(employee, scan(), name="a.pdf")
    work()
    o = get(employee, oid)
    assert [i["kind"] for i in o["issues"]] == ["check"] and says in o["issues"][0]["message"], o["issues"]
    fix = {"reading_checked": True, "lines": [{"line_no": 1, "quantity": 12}]}
    assert employee.post(f"/orders/{oid}/resume", fix).status_code == 200
    work()
    assert get(employee, oid)["status"] == "completed" and ms.orders[0]["salesOrderLines"][1]["quantity"] == 12


def test_line_total_that_does_not_fit_the_quantity():
    source = "A-1 Pen 24 6.40 1536.00"
    line = answer()["lines"][0] | {"code": "A-1", "description": "Pen", "line_total": "1536.00"}
    po = reading.grounded(answer(lines=[line]), source)
    ours = SimpleNamespace(
        line_no=1, raw_code="A-1", raw_description="Pen", raw_color="", raw_size="", quantity=Decimal(24),
        po_unit_price=Decimal("6.40"),
    )  # fmt: skip
    (issue,) = reading.doubts({}, po, "1", [ours])
    assert "24 × $6.40 isn’t the printed total of $1,536.00" in issue.message


# ---- Business Central ----
def later(oid, minutes=10):
    """Move the clock, as if the wait after a lost connection were over."""
    with transaction() as db:
        db.get(Order, oid).creation_attempted_at -= timedelta(minutes=minutes)
        db.execute(text("update jobs set run_after = now()"))


@pytest.mark.parametrize("saved", [True, False])
def test_a_lost_connection_never_creates_two_orders(ms, employee, submit, work, saved):
    ms.fail = [("POST https://api.businesscentral", "lost after saving" if saved else "lost")]
    oid = submit(employee, scan(), name="a.pdf")
    work()
    if not saved:  # it could still appear, so nothing is created yet
        assert get(employee, oid)["status"] == "creating_so" and ms.count("/salesOrders", "POST") == 1
        later(oid)
        work()
    assert get(employee, oid)["status"] == "completed"
    assert len(ms.orders) == 1 and ms.count("/salesOrders", "POST") == (1 if saved else 2)


def test_a_failed_lookup_before_creating_does_not_cause_the_long_wait(ms, employee, submit, work, monkeypatch):
    """Nothing was sent yet, so there is nothing to wait for."""
    create = SandboxBusinessCentral.create_order

    def failing_once(self, order):
        monkeypatch.setattr(SandboxBusinessCentral, "create_order", create)
        self._cache.clear()
        ms.fail = [("/items", "lost")]
        create(self, order)

    monkeypatch.setattr(SandboxBusinessCentral, "create_order", failing_once)
    oid = submit(employee, scan(), name="a.pdf")
    work()  # repeats after the normal short wait
    assert get(employee, oid)["status"] == "completed" and not ms.fail
    assert len(ms.orders) == ms.count("/salesOrders", "POST") == 1


def test_an_order_that_differs_from_what_was_sent_goes_to_a_person(ms, employee, submit, work, monkeypatch):
    create = ms.create

    def incomplete(body):
        create(body)
        ms.orders[-1]["salesOrderLines"].pop()
        return httpx.Response(201, json={})

    monkeypatch.setattr(ms, "create", incomplete)
    oid = submit(employee, scan(), name="a.pdf")
    work()
    o = get(employee, oid)
    assert [i["kind"] for i in o["issues"]] == ["so_check"] and "SO-001" in o["issues"][0]["message"]
    assert employee.post(f"/orders/{oid}/cancel", {}).status_code == 409  # SO-001 would be left behind
    assert employee.post(f"/orders/{oid}/resume", {"po_number": "other"}).status_code == 409
    assert employee.post(f"/orders/{oid}/resume", {"so_checked": True}).status_code == 200
    work()
    assert get(employee, oid)["status"] == "completed" and len(ms.orders) == 1


def test_refused_order_goes_to_a_person_with_the_reason(ms, employee, submit, work):
    refusal = httpx.Response(400, json={"error": {"code": "Application_DialogException", "message": "C1 is blocked."}})
    ms.fail = [("POST https://api.businesscentral", refusal)]
    oid = submit(employee, scan(), name="a.pdf")
    work()
    o = get(employee, oid)
    assert o["status"] == "needs_review" and "C1 is blocked." in o["issues"][0]["message"]
    assert employee.post(f"/orders/{oid}/resume", {}).status_code == 200
    work()
    assert get(employee, oid)["status"] == "completed"


def test_po_already_in_business_central_is_a_duplicate(ms, employee, submit, work):
    done = {"number": "INV-9", "externalDocumentNumber": "7001", "customerNumber": "C1", "totalAmountExcludingTax": 5}
    ms.invoices = [done]
    oid = submit(employee, scan(), name="a.pdf")
    work()
    (issue,) = get(employee, oid)["issues"]
    assert issue["kind"] == "duplicate" and "INV-9" in issue["message"]


def test_an_address_that_cannot_be_split_goes_to_a_person(ms, employee, submit, work):
    ms.content, ms.ai = SCAN.replace(", IL 62701", ""), answer(ship_to="200 Sample Street, Springfield")
    oid = submit(employee, scan(), name="a.pdf")
    work()
    assert [i["kind"] for i in get(employee, oid)["issues"]] == ["shipping"] and ms.orders == []


@pytest.mark.parametrize(
    ("environments", "used"),
    [
        ([{"name": "Sandbox-Test", "type": "Sandbox"}], True),
        ([{"name": "sandbox-test", "type": "Production"}], False),
        ([], True),  # not listed, but the name says sandbox
    ],
)
def test_only_a_sandbox_is_ever_used(ms, environments, used):
    ms.environments = environments
    bc = bc_module.business_central()
    if used:
        assert bc.customer("C1")
    else:
        with pytest.raises(bc_module.base.TemporaryBCError, match="Sandbox"):
            bc.customer("C1")
        assert ms.count("/api/v2.0/") == 0


def test_production_is_refused_when_its_type_cannot_be_read(ms, monkeypatch):
    monkeypatch.setattr(get_settings(), "bc_environment", "Production")
    ms.fail = [("environments/v1.2", httpx.Response(403, json={"error": {"code": "x", "message": "x"}}))]
    with pytest.raises(bc_module.base.TemporaryBCError, match="Sandbox"):
        bc_module.business_central().customer("C1")
    assert ms.count("/api/v2.0/") == 0


def test_customer_text_cannot_change_a_search(ms):
    assert bc_module.business_central().customer("x' or number ne '") is None
    assert "x'' or number ne ''" in httpx.URL(ms.calls[-1][1]).params["$filter"]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("Ann's Shop, Ann Lee, 12 Oak St, Suite 4, New York, NY 10001-1234, USA", ["Ann's Shop", "Ann Lee", "12 Oak St", "Suite 4", "New York", "NY", "10001-1234"]),
        ("PO Box 12\nAustin TX 78701", ["", "", "PO Box 12", "", "Austin", "TX", "78701"]),
        ("Acme, 1 Test Rd, Springfield", None),
        ("1 Test Rd, Springfield, ZZ 12345", None),
        ("Acme, Springfield, IL 62701", None),
    ],
)  # fmt: skip
def test_address_parts(given, expected):
    found = split_address(given)
    assert (list(found.values()) if found else None) == expected


# ---- Power Automate ----
def test_events_wait_until_the_flow_accepts_them(ms, employee, submit, work):
    ms.fail = [(FLOW, httpx.Response(500)), (FLOW, httpx.Response(401))]
    oid = submit(employee, scan(), name="a.pdf")
    work()
    assert get(employee, oid)["status"] == "completed"  # orders don't wait for Power Automate
    for expected in (0, 0, 1):
        with transaction() as db:
            db.execute(text("update outgoing_events set next_try_at = now()"))
        send_events()
        assert len(ms.events) == expected
    with transaction() as db:
        event = db.query(OutgoingEvent).one()
        assert (event.attempts, event.problem, event.next_try_at) == (3, "", None) and event.sent_at


def test_review_event_names_the_questions(ms, employee, submit, work):
    ms.ai = answer(po_number=None)
    submit(employee, scan(), name="a.pdf")
    work()
    send_events()
    assert (ms.events[0]["event"], ms.events[0]["questions"]) == ("needs_review", ["PO number missing"])


def test_nothing_is_saved_for_power_automate_when_it_is_off(employee, submit, work):
    submit(employee)
    work()
    with transaction() as db:
        assert db.query(OutgoingEvent).count() == 0


# ---- Configuration ----
def test_connections_page(ms, admin, employee):
    assert employee.get("/connections").status_code == 403
    r = admin.get("/connections")
    assert [c["on"] for c in r.json()] == [True] * 4 and not [s for s in SECRETS if s in r.text]
    for key in ("ocr", "ai", "business_central"):
        assert admin.post(f"/connections/{key}/check").json()["ok"] is True
    assert ms.pages_read == [] and ms.count("chat/completions") == 0
    ms.fail = [("/documentintelligence/info", httpx.Response(401))]
    assert admin.post("/connections/ocr/check").json() == {
        "ok": False,
        "message": "Text recognition refused the application’s key.",
    }


def test_everything_is_off_by_default(admin):
    assert [c["on"] for c in admin.get("/connections").json()] == [False] * 4
    assert admin.post("/connections/ai/check").json()["ok"] is False


@pytest.mark.parametrize(
    "wrong",
    [
        {"business_central_mode": "production"},
        {"business_central_mode": "live"},
        {"business_central_mode": "sandbox"},
        {"ocr_mode": "azure_free"},
        {"ai_mode": "azure_openai", "ai_endpoint": "https://x"},
        {"power_automate_url": FLOW},
        {"power_automate_url": FLOW.replace("https", "http"), "power_automate_sign_in": "url"},
    ],
)
def test_unsafe_or_incomplete_settings_stop_the_start(wrong):
    with pytest.raises(ValidationError):
        Settings(**wrong)


def test_sign_in_token_is_reused(ms):
    bc = bc_module.business_central()
    bc.customer("C1"), bc.customer("C2")
    assert ms.count("login.microsoftonline.com") == 1
