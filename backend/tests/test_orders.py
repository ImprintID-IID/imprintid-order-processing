import io
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from openpyxl import Workbook, load_workbook
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy import text

from app import worker
from app.core.db import engine, transaction
from app.engine import pipeline, queue
from app.integrations.business_central.base import TemporaryBCError
from app.integrations.business_central.simulated import SimulatedBusinessCentral
from app.models import SimSalesOrder

from .conftest import PO


def get(who, order_id):
    return who.get(f"/orders/{order_id}").json()


def kinds(order):
    return [i["kind"] for i in order["issues"]]


def sales_orders():
    with transaction() as db:
        return db.query(SimSalesOrder).all()


def test_clean_po_becomes_an_open_sales_order(employee, submit, work):
    oid = submit(employee)
    assert get(employee, oid)["status"] == "queued"
    work()
    o = get(employee, oid)
    assert o["status"] == "completed", o["issues"]
    assert (o["customer_no"], o["vendor"], float(o["order_value"])) == ("DEMO-C1001", "IID", 36 * 6.4)
    assert [x["variant_code"] for x in o["lines"]] == ["NAV-L", "NAV-XL"]
    (so,) = sales_orders()
    assert so.released is False and so.reference == o["reference"] and o["so_number"].startswith("DEMO-SO")
    assert [h["status"] for h in o["history"]] == [
        "submitted", "queued", "processing", "extracting", "validating", "creating_so", "completed",
    ]  # fmt: skip


def pdf(lines):
    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=letter)
    for y, cells in enumerate(lines):
        for x, cell in cells:
            page.drawString(x, 740 - y * 18, cell)
    page.save()
    return out.getvalue()


def test_pdf_and_excel_size_breakdown(employee, submit, work):
    a = submit(
        employee,
        pdf([
            [(40, "Purchase Order No: 8812")],
            [(40, "Ship To: 1 Test Road, Springfield")],
            [],
            [(40, "Item #"), (140, "Description"), (320, "Color"), (400, "Qty"), (460, "Unit Price")],
            [(40, "PN-10"), (140, "Click Ballpoint Pen"), (320, "Blue"), (400, "1,000"), (460, "$0.62")],
            [(320, "Total"), (460, "$620.00")],
        ]),
        name="a.pdf",
    )  # fmt: skip
    book = Workbook()
    for row in (
        ["PO Number:", "X-55"], ["Ship To:", "9 Demo Ave, Springfield"], [],
        ["Style", "Description", "Colour", "S", "M", "XXL", "Price"], ["TS-500", "Tee", "black", 5, None, 7, 6.4],
    ):  # fmt: skip
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    b = submit(employee, out.getvalue(), name="b.xlsx")
    work()
    first, second = get(employee, a), get(employee, b)
    assert first["status"] == "completed", first["issues"]
    assert [(x["item_no"], float(x["quantity"])) for x in first["lines"]] == [("DEMO-2001", 1000)]
    assert second["status"] == "completed", (second["issues"], second["text"])
    assert [(x["variant_code"], float(x["quantity"])) for x in second["lines"]] == [("BLA-S", 5), ("BLA-2XL", 7)]


def test_unclear_values_go_to_review_and_are_never_guessed(employee, submit, work, admin):
    content = PO.format(po="A-1", qty="").replace("DEMO-1001 |", "XJ-9 |").replace("| Navy |", "| Midnight |")
    oid = submit(employee, content, customer_email="office@harbor.example")
    work()
    o = get(employee, oid)
    assert o["status"] == "needs_review"
    assert set(kinds(o)) == {"customer", "item", "quantity"}
    assert o["customer_no"] is None and o["lines"][0]["item_no"] is None
    fix = {"customer_no": "DEMO-C1004", "remember": True, "lines": [{"line_no": 1, "item_no": "DEMO-1001", "quantity": 5},
           {"line_no": 2, "item_no": "DEMO-1001"}]}  # fmt: skip
    assert employee.post(f"/orders/{oid}/resume", fix).status_code == 200
    work()
    o = get(employee, oid)
    assert kinds(o) == ["variant", "variant"] and o["issues"][0]["choices"][0]["code"].endswith("-L")
    bad = employee.post(f"/orders/{oid}/resume", {"lines": [{"line_no": 1, "variant_code": "MADE-UP"}]})
    assert bad.status_code == 422
    fix = {
        "remember": True,
        "lines": [{"line_no": 1, "variant_code": "NAV-L"}, {"line_no": 2, "variant_code": "NAV-XL"}],
    }
    employee.post(f"/orders/{oid}/resume", fix)
    work()
    assert get(employee, oid)["status"] == "completed"
    proposed = admin.get("/mappings").json()
    assert {m["kind"] for m in proposed} == {"customer_email", "item", "variant"}
    assert admin.get("/mappings?status=approved").json() == []

    # Proposals change nothing until approved. After approval the same wording needs no review.
    again = submit(
        employee, content.replace("A-1", "A-2").replace("|  |", "| 9 |"), customer_email="office@harbor.example"
    )
    work()
    assert get(employee, again)["status"] == "needs_review"
    employee.post(f"/orders/{again}/cancel", {})
    for m in proposed:
        assert admin.post(f"/mappings/{m['id']}/decision", {"decision": "approve"}).status_code == 200
        assert admin.post(f"/mappings/{m['id']}/decision", {"decision": "approve"}).status_code == 409
    third = submit(
        employee, content.replace("A-1", "A-3").replace("|  |", "| 9 |"), customer_email="office@harbor.example"
    )
    work()
    assert get(employee, third)["status"] == "completed", get(employee, third)["issues"]


def test_price_difference_needs_a_choice_and_a_reason(employee, submit, work):
    oid = submit(employee, PO.format(po="P1", qty=10).replace("6.40", "5.90"))
    work()
    assert kinds(get(employee, oid)) == ["price", "price"]
    choose = [{"line_no": 1, "price_choice": "po"}, {"line_no": 2, "price_choice": "bc"}]
    assert employee.post(f"/orders/{oid}/resume", {"lines": choose}).json()["field"] == "reason"
    employee.post(f"/orders/{oid}/resume", {"lines": choose, "reason": "Agreed with the customer"})
    work()
    assert float(get(employee, oid)["order_value"]) == pytest.approx(10 * 5.9 + 12 * 6.4)


def test_mixed_vendors_and_wrong_vendor_need_a_decision(employee, submit, work):
    mixed = submit(employee, PO.format(po="V1", qty=1) + "DEMO-2001 | Pen | Blue |  | 5 | 0.62\n")
    wrong = submit(employee, po="V2", vendor="Mango")
    work()
    assert kinds(get(employee, mixed)) == ["vendor"] and kinds(get(employee, wrong)) == ["vendor"]


def test_scan_can_be_entered_by_hand(employee, submit, work):
    oid = submit(employee, b"\x89PNG\r\n\x1a\n" + b"0" * 50, name="scan.png")
    work()
    assert kinds(get(employee, oid)) == ["document"]
    fix = {
        "po_number": "H-1",
        "ship_to": "5 Hand St",
        "lines": [{"line_no": 1, "item_no": "DEMO-5001", "variant_code": "RED", "quantity": 100}],
    }
    assert employee.post(f"/orders/{oid}/resume", fix).status_code == 200
    work()
    assert get(employee, oid)["status"] == "completed"


# ---- No duplicates ----
def test_same_po_twice_goes_to_review(employee, person, submit, work):
    first, other = submit(employee, po="PO-55"), person()
    second = submit(other, po="po 55", qty=99)
    work()
    o = get(other, second)
    assert kinds(o) == ["duplicate"] and get(employee, first)["so_number"] in o["issues"][0]["message"]
    assert other.get(f"/orders/{first}").status_code == 404
    assert other.post(f"/orders/{second}/resume", {"not_duplicate": True}).status_code == 422  # reason needed
    assert other.post(f"/orders/{second}/confirm-duplicate").json()["status"] == "duplicate"
    assert len(sales_orders()) == 1


def test_parallel_workers_never_create_two_orders(employee, submit):
    ids = [submit(employee, po="PO-900", qty=n + 1) for n in range(8)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: worker.run_one(), range(24)))
    states = [get(employee, i)["status"] for i in ids]
    assert states.count("completed") == 1 and len(sales_orders()) == 1, states


def test_lost_reply_does_not_create_a_second_order(employee, submit, work, monkeypatch):
    real, calls = SimulatedBusinessCentral.create_order, []

    def lose_reply(self, order):
        calls.append(1)
        real(self, order)
        raise TemporaryBCError

    monkeypatch.setattr(SimulatedBusinessCentral, "create_order", lose_reply)
    oid = submit(employee)
    work()
    assert get(employee, oid)["status"] == "completed" and len(calls) == 1 and len(sales_orders()) == 1


def test_worker_that_dies_after_creating_is_recovered(employee, submit, work, monkeypatch):
    class Killed(BaseException):
        pass

    def die(*_):
        raise Killed

    oid = submit(employee)
    with monkeypatch.context() as m:
        m.setattr(pipeline, "finish", die)
        with pytest.raises(Killed):
            worker.run_one()
    assert get(employee, oid)["status"] == "creating_so" and not worker.run_one()
    assert employee.post(f"/orders/{oid}/cancel", {}).status_code == 409
    with engine().begin() as c:
        c.execute(text("update jobs set lease_until = now() - interval '1 second'"))
    work()
    assert get(employee, oid)["status"] == "completed" and len(sales_orders()) == 1


def test_outage_fails_after_retries_then_retry_works(employee, submit, work, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(SimulatedBusinessCentral, "customers_by_email", lambda *_: (_ for _ in ()).throw(TemporaryBCError()))
        oid = submit(employee)
        work()
    o = get(employee, oid)
    assert o["status"] == "failed" and o["can_retry"] and [h["status"] for h in o["history"]].count("queued") == 3
    employee.post(f"/orders/{oid}/retry")
    work()
    assert get(employee, oid)["status"] == "completed"


def test_cancel_after_failure_finds_an_order_that_exists(employee, submit, work, monkeypatch):
    with monkeypatch.context() as m:
        real = SimulatedBusinessCentral.create_order

        def lost(bc, order):
            real(bc, order)
            m.setattr(SimulatedBusinessCentral, "find_order", lambda *_: (_ for _ in ()).throw(TemporaryBCError()))
            raise TemporaryBCError

        m.setattr(SimulatedBusinessCentral, "create_order", lost)
        oid = submit(employee)
        work()
        assert get(employee, oid)["status"] == "failed"
        assert employee.post(f"/orders/{oid}/cancel", {}).status_code == 503
    assert employee.post(f"/orders/{oid}/cancel", {}).status_code == 409
    assert get(employee, oid)["status"] == "completed"


def test_cancelled_job_stops_a_running_worker(employee, submit):
    oid = submit(employee)
    with transaction() as db:
        lease = queue.claim(db)
    employee.post(f"/orders/{oid}/cancel", {})
    pipeline.run(lease)
    assert get(employee, oid)["status"] == "cancelled" and not sales_orders()


def test_unexpected_error_fails_one_order_only(employee, submit, work, monkeypatch, capfd):
    real = pipeline.read_fields

    def boom(extraction):
        if "BAD" in extraction["text"]:
            raise RuntimeError("secret customer text")
        return real(extraction)

    monkeypatch.setattr(pipeline, "read_fields", boom)
    bad, good = submit(employee, po="BAD-1"), submit(employee, po="OK-1")
    work()
    assert (get(employee, bad)["status"], get(employee, good)["status"]) == ("failed", "completed")
    assert "secret customer text" not in capfd.readouterr().out


def test_emergency_stop(admin, employee, submit, work):
    oid = submit(employee)
    admin.call("PATCH", "/settings", json={"processing_paused": True})
    work()
    assert get(employee, oid)["status"] == "queued"
    admin.call("PATCH", "/settings", json={"processing_paused": False})
    work()
    assert get(employee, oid)["status"] == "completed"


def test_urgent_first_and_fair_between_people(employee, person, submit):
    other = person()
    for n in range(3):
        submit(employee, po=f"E{n}")
    theirs, urgent = submit(other, po="T1"), submit(employee, po="U1", priority=2)
    order = []
    for _ in range(3):
        with transaction() as db:
            order.append(str(queue.claim(db).order_id))
    assert order[0] == urgent and order[1] == theirs


def test_database_refuses_impossible_status(employee, submit, work):
    oid = submit(employee)
    work()
    with pytest.raises(Exception, match="cannot change"), engine().begin() as c:
        c.execute(text("update orders set status='queued' where id=:i"), {"i": oid})


# ---- Access and files ----
def test_employees_see_only_their_own(admin, employee, person, submit, work):
    oid, other = submit(employee, po="S1"), person()
    work()
    assert other.get("/orders").json()["total"] == 0 and admin.get("/orders").json()["total"] == 1
    for method, path in [
        ("GET", ""),
        ("GET", "/document"),
        ("POST", "/retry"),
        ("POST", "/cancel"),
        ("POST", "/resume"),
        ("POST", "/confirm-duplicate"),
    ]:
        assert other.call(method, f"/orders/{oid}{path}", json={} if method == "POST" else None).status_code == 404
    assert employee.post(f"/orders/{oid}/reassign", {"user_id": str(other.id)}).status_code == 403
    assert admin.post(f"/orders/{oid}/reassign", {"user_id": str(other.id)}).status_code == 200
    assert other.get(f"/orders/{oid}").status_code == employee.get(f"/orders/{oid}").status_code == 200
    assert other.get("/dashboard").json()["summary"]["submitted"] == 1
    assert other.get("/performance/mine").json()["summary"]["submitted"] == 0


def test_cannot_submit_someone_elses_upload(employee, person):
    up = employee.post("/uploads", files={"file": ("a.txt", "hello")}).json()["id"]
    body = {"items": [{"document_id": up, "customer_email": "a@b.example"}]}
    r = person().post("/submissions", body, headers={"idempotency-key": "k" * 10})
    assert r.status_code == 404


@pytest.mark.parametrize(
    "name,data", [("a.exe", b"MZ"), ("a.pdf", b"<html>"), ("a.txt", b""), ("noext", b"x"), ("a.svg", b"<svg/>"), ("a.doc", b"x")]
)  # fmt: skip
def test_bad_files_are_refused(employee, name, data):
    assert employee.post("/uploads", files={"file": (name, data)}).status_code == 422


def test_damaged_file_goes_to_review(employee, submit, work):
    oid = submit(employee, b"%PDF-1.7 broken", name="x.pdf")
    work()
    assert kinds(get(employee, oid)) == ["document"]


def test_repeated_submission_returns_the_first_result(employee):
    up = employee.post("/uploads", files={"file": ("a.txt", PO.format(po="R1", qty=1))}).json()["id"]
    body = {"items": [{"document_id": up, "customer_email": "orders@northwind.example"}]}
    key = {"idempotency-key": uuid.uuid4().hex}
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda _: employee.post("/submissions", body, headers=key), range(4)))
    assert {r.status_code for r in replies} == {201} and len({r.json()["batch"] for r in replies}) == 1
    assert employee.get("/orders").json()["total"] == 1


def test_document_download_is_safe_and_logged(admin, employee, submit):
    oid = submit(employee, name='we"ird\nname.txt')
    r = employee.get(f"/orders/{oid}/document")
    assert (
        r.headers["content-disposition"].startswith("attachment") and r.headers["x-content-type-options"] == "nosniff"
    )
    assert "document.opened" in [e["action"] for e in admin.get("/activity").json()]


def test_search_and_exports(employee, submit, work):
    submit(employee, po="=1+1", name="=cmd.txt")
    submit(employee, po="Z_1")
    work()
    assert employee.get("/orders?q=z_1").json()["total"] == 1
    assert employee.get("/orders?q=%25").json()["total"] == 0
    assert employee.get("/orders?status=completed&status=failed&sort=po_number&down=false").status_code == 200
    csv_text = employee.get("/orders/export?kind=csv&columns=filename,order_value").content.decode("utf-8-sig")
    assert csv_text.splitlines()[0] == "Original file,Order value" and "'=cmd.txt" in csv_text
    book = load_workbook(io.BytesIO(employee.get("/orders/export?kind=xlsx").content))
    assert book.active.max_row == 3


def test_reports(admin, employee, submit, work):
    submit(employee, po="M1")
    submit(employee, po="M2", customer_email="nobody@x.example")
    work()
    r = admin.get("/reports").json()
    me = next(p for p in r["people"] if p["id"] == str(employee.id))
    assert (me["submitted"], me["completed"], me["needs_review"], me["first_pass_rate"]) == (2, 1, 1, 0.5)
    assert r["issues"][0]["title"] == "Customer not identified"
    assert employee.get("/notifications").json()["to_review"] == 1


def test_unused_uploads_are_removed(employee):
    employee.post("/uploads", files={"file": ("a.txt", "hello")})
    with engine().begin() as c:
        c.execute(text("update documents set created_at = now() - interval '2 days'"))
    worker.clean_up()
    with engine().connect() as c:
        assert c.execute(text("select count(*) from documents")).scalar() == 0


def test_notes_are_kept_and_private(employee, person, submit):
    oid = submit(employee)
    assert employee.post(f"/orders/{oid}/notes", {"text": "Customer called"}).status_code == 204
    assert [n["text"] for n in get(employee, oid)["notes"]] == ["Customer called"]
    assert person().post(f"/orders/{oid}/notes", {"text": "x"}).status_code == 404


def test_a_vendor_that_is_off_cant_be_chosen(admin, employee):
    assert admin.call("PATCH", "/settings", json={"vendors_off": ["Mango"]}).status_code == 200
    off = {v["key"] for v in employee.get("/catalog/vendors").json() if not v["enabled"]}
    assert off == {"Mango"}
    document = employee.call("POST", "/uploads", files={"file": ("po.txt", PO)}).json()["id"]
    item = {"document_id": document, "customer_email": "buyer@example.com", "vendor": "Mango"}
    r = employee.post("/submissions", {"items": [item]}, headers={"idempotency-key": str(uuid.uuid4())})
    assert r.status_code == 422, r.text


def test_performance_pages(admin, employee, submit, work):
    submit(employee)
    work()
    mine = employee.get("/performance/mine").json()
    assert mine["summary"]["completed"] == 1 and mine["vendors"][0]["vendor"] == "IID"
    assert mine["weeks"][-1]["first_pass_rate"] == 1 and mine["hours"][0]["orders"] == 1 and mine["previous"] is None
    assert employee.get("/performance/all").status_code == 403
    assert admin.get("/performance/all").json()["summary"]["submitted"] == 1
    assert employee.get("/orders?reviewed=true").json()["total"] == 0


def test_profiles_and_trend(admin, employee, person, submit, work):
    oid = submit(employee)
    work()
    trend = employee.get("/trend?interval=month&count=3").json()
    assert len(trend) == 3 and (trend[-1]["submitted"], trend[-1]["first_pass"]) == (1, 1)
    mine = employee.get("/profile/mine").json()
    assert len(mine["days"]) == 63 and mine["days"][-1]["completed"] == 1
    assert mine["month"]["summary"]["submitted"] == 1 and mine["month"]["team"] is None
    assert mine["highlights"]["busiest"]["count"] == 1 and mine["highlights"]["fastest"]["id"] == oid
    assert employee.get(f"/profile/{admin.id}").status_code == 403
    seen = admin.get(f"/profile/{employee.id}").json()
    assert seen["month"]["team"]["submitted"] == 1
    other = person()
    assert other.get("/trend?interval=week").json()[-1]["submitted"] == 0
    assert other.get("/profile/mine").json()["highlights"] is None
    (card,) = [c for c in admin.get("/people/recent").json() if c["id"] == str(employee.id)]
    assert card["bars"][-1] == 1 and employee.get("/people/recent").status_code == 403


def test_date_ranges(employee, person, submit):
    from datetime import datetime, timedelta

    from app.core.config import get_settings

    now = datetime.now(get_settings().tz)
    old, new = submit(employee, po="PO-1"), submit(employee, po="PO-2")
    ten_ago = now - timedelta(days=10)
    with transaction() as db:
        db.execute(text("update orders set created_at = :t where id = :i"), {"t": ten_ago, "i": old})
    day, today = str(ten_ago.date()), str(now.date())

    def ids(**dates):
        return {o["id"] for o in employee.get("/orders", params=dates).json()["orders"]}

    assert ids(start=day, end=day) == {old} and ids(start=today) == {new} and ids(start=day) == {old, new}
    assert employee.get("/dashboard", params={"start": day, "end": day}).json()["summary"]["submitted"] == 1
    everything = employee.get("/activity/mine").json()
    assert employee.get("/activity/mine", params={"start": today, "end": today}).json() == everything
    assert employee.get("/activity/mine", params={"end": day}).json() == []
    # Someone else's activity isn't reachable with any dates.
    assert person().get(f"/users/{employee.id}/activity", params={"start": day}).status_code == 403
    for path in ("/orders", "/dashboard", "/performance/mine", "/activity/mine"):
        for bad in ({"start": today, "end": day}, {"start": "0002-01-01"}, {"end": "9999-12-31"}):
            assert employee.get(path, params=bad).status_code == 422, (path, bad)
