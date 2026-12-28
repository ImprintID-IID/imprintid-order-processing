import io
from concurrent.futures import ThreadPoolExecutor

import pytest
from openpyxl import Workbook
from sqlalchemy import text

from app.core.db import transaction
from app.models import User

from .conftest import Person


def test_create_and_first_sign_in(admin):
    r = admin.post("/users", {"full_name": "José Álvarez", "email": "shared@imprint.example"})
    assert r.status_code == 201
    user = r.json()["user"]
    assert (user["username"], user["status"], user["role"]) == ("jose.alvarez", "pending", "employee")
    p = Person(user["id"], user["username"], r.json()["temporary_password"])
    p.sign_in()
    p.finish()
    seen = admin.get(f"/users/{user['id']}").json()
    assert seen["status"] == "active" and seen["last_login_at"] and seen["mfa_enabled"]


def test_email_may_repeat_but_username_may_not(admin):
    shared = "orders@imprint.example"
    assert admin.post("/users", {"full_name": "First Person", "email": shared}).status_code == 201
    assert admin.post("/users", {"full_name": "Second Person", "email": shared}).status_code == 201
    r = admin.post("/users", {"full_name": "Other", "username": "FIRST.person"})
    assert r.status_code == 409 and "username" in r.json()["fields"]


def upload(admin, name, data, save=False):
    return admin.post(f"/users/import?save={str(save).lower()}", files={"file": (name, data)})


def test_import_checks_first_and_saves_all_or_nothing(admin):
    bad = "Full name,Username,Role,Email\nAda One,ada.one,Employee,\nBo Two,ada.one,Boss,nope\n"
    rows = upload(admin, "people.csv", bad).json()["rows"]
    assert rows[0]["errors"].keys() == {"username"} and rows[1]["errors"].keys() == {"username", "role", "email"}
    assert upload(admin, "people.csv", bad, save=True).status_code == 422
    assert len(admin.get("/users").json()["users"]) == 1

    good = "Full name,Role\nAda One,Employee\nBo Two,Master Admin\n"
    created = upload(admin, "people.csv", good, save=True).json()["created"]
    assert [(u["username"], u["status"], u["has_password"]) for u in created] == [
        ("ada.one", "pending", False),
        ("bo.two", "pending", False),
    ]
    p = Person(created[0]["id"], "ada.one", "")
    assert p.sign_in("anything at all").status_code == 401
    p.password = admin.post(f"/users/{p.id}/temporary-password").json()["temporary_password"]
    assert p.sign_in().json()["step"] == "change_password"


def test_import_from_excel_and_password_column(admin):
    book = Workbook()
    book.active.append(["Name", "Username"])
    book.active.append(["Cy Three", "cy3"])
    out = io.BytesIO()
    book.save(out)
    assert upload(admin, "p.xlsx", out.getvalue()).json()["rows"][0]["errors"] == {}
    assert upload(admin, "p.csv", "Name,Password\nA B,secret\n").json()["code"] == "password_column"
    assert upload(admin, "p.xlsx", b"PK\x03\x04junk").status_code == 422


@pytest.mark.parametrize("action", ["deactivate", "lock"])
def test_blocking_an_account_ends_its_sessions(admin, employee, action):
    assert admin.post(f"/users/{employee.id}/{action}").status_code == 200
    assert employee.get("/orders").status_code == 401
    assert employee.sign_in().status_code == 403
    assert employee.sign_in("wrong wrong wrong").status_code == 401  # reason only with the right password
    undo = {"deactivate": "activate", "lock": "unlock"}[action]
    admin.post(f"/users/{employee.id}/{undo}")
    if action == "deactivate":  # a new temporary password is needed after time away
        assert employee.sign_in().json()["code"] == "temporary_expired"
        employee.password = admin.post(f"/users/{employee.id}/temporary-password").json()["temporary_password"]
    assert employee.sign_in().status_code == 200


def test_unlock_clears_failed_tries(admin, employee):
    for _ in range(5):
        employee.sign_in("wrong wrong wrong")
    assert admin.get(f"/users/{employee.id}").json()["status"] == "locked"
    admin.post(f"/users/{employee.id}/unlock")
    assert employee.sign_in().status_code == 200


def test_reset_password_keeps_authenticator_and_reset_mfa_removes_it(admin, employee):
    employee.password = admin.post(f"/users/{employee.id}/temporary-password").json()["temporary_password"]
    assert employee.get("/orders").status_code == 401
    assert employee.sign_in().json()["step"] == "mfa_code"  # a temporary password alone isn't enough
    employee.finish()
    assert any("reset your password" in n["text"] for n in employee.get("/notifications").json()["items"])
    admin.post(f"/users/{employee.id}/reset-mfa")
    assert employee.get("/orders").status_code == 401
    assert employee.sign_in().json()["step"] == "mfa_setup"


def test_temporary_password_expires(admin, employee):
    employee.password = admin.post(f"/users/{employee.id}/temporary-password").json()["temporary_password"]
    with transaction() as db:
        db.execute(text("update user_credentials set temporary_expires_at = now() - interval '1 second'"))
    assert employee.sign_in().json()["code"] == "temporary_expired"


def test_role_change_applies_at_once(admin, employee):
    assert admin.call("PATCH", f"/users/{employee.id}", json={"role": "master_admin"}).status_code == 200
    assert employee.get("/orders").status_code == 401
    employee.sign_in()
    employee.finish()
    assert employee.get("/users").status_code == 200


def test_admin_cannot_change_own_access(admin, person):
    person("master_admin")
    for path in ("deactivate", "lock", "temporary-password", "reset-mfa"):
        assert admin.post(f"/users/{admin.id}/{path}").status_code == 403
    assert admin.call("PATCH", f"/users/{admin.id}", json={"role": "employee"}).status_code == 403


def test_two_admins_cannot_remove_each_other(person):
    for _ in range(5):
        a, b = person("master_admin"), person("master_admin")
        with transaction() as db:
            others = db.query(User).filter(User.id.notin_([a.id, b.id]), User.role == "master_admin")
            others.update({"status": "deactivated"})
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda x: x[0].post(f"/users/{x[1].id}/deactivate"), [(a, b), (b, a)]))
        with transaction() as db:
            assert db.query(User).filter_by(role="master_admin", status="active").count() == 1


def test_username_is_fixed_after_first_sign_in(admin, employee):
    r = admin.call("PATCH", f"/users/{employee.id}", json={"username": "new.name"})
    assert r.status_code == 422


def test_sessions_and_activity(admin, employee):
    seen = admin.get(f"/users/{employee.id}").json()
    assert len(seen["live_sessions"]) == 1
    assert admin.call("DELETE", f"/users/{employee.id}/sessions").json()["ended"] == 1
    assert employee.get("/orders").status_code == 401
    actions = [e["action"] for e in admin.get(f"/users/{employee.id}/activity").json()]
    assert {"sign_in.success", "session.ended", "mfa.enabled"} <= set(actions)


def test_employee_cannot_reach_admin_functions(admin, employee, person):
    other = person()
    tries = [
        ("GET", "/users"), ("POST", "/users"), ("GET", f"/users/{other.id}"), ("PATCH", f"/users/{employee.id}"),
        ("POST", f"/users/{other.id}/temporary-password"), ("POST", f"/users/{other.id}/unlock"),
        ("DELETE", f"/users/{other.id}/sessions"), ("GET", f"/users/{other.id}/activity"), ("GET", "/activity"),
        ("GET", "/reports"), ("GET", f"/performance/{other.id}"), ("GET", "/settings"), ("PATCH", "/settings"),
        ("GET", "/mappings"),
    ]  # fmt: skip
    for method, path in tries:
        json = {"full_name": "X Y"} if method in ("POST", "PATCH") else None
        assert employee.call(method, path, json=json).status_code == 403, path
    assert employee.get("/activity/mine").status_code == 200


def test_profile_picture(admin, employee, person):
    picture = b"\xff\xd8\xff" + b"x" * 50 + b"\xff\xd9"

    def send(data):
        return employee.call("PUT", "/auth/avatar/photo", files={"file": ("me.jpg", data)}).status_code

    assert send(b"<svg onload=alert(1)>") == 422 and send(picture + b"x" * 200_000 + b"\xff\xd9") == 422
    assert send(picture) == 204
    r = employee.get(f"/users/{employee.id}/photo")
    assert r.content == picture and r.headers["content-type"] == "image/jpeg"
    assert admin.get(f"/users/{employee.id}/photo").status_code == 200
    assert person().get(f"/users/{employee.id}/photo").status_code == 404
    assert employee.call("PUT", "/auth/avatar/color", json={"color": 3}).status_code == 204
    me = employee.get("/auth/me").json()["user"]
    assert me["color"] == 3 and me["photo"] is None


# ---- The three roles ----
def test_admin_does_everything_except_touch_a_master_admin(admin, person):
    """`admin` is a Master Admin. The boss's assistant, an Admin, must never be able to take over that account."""
    helper = person("admin")
    boss = f"/users/{admin.id}"
    tries = [
        ("PATCH", boss, {"role": "employee"}), ("PATCH", boss, {"full_name": "New Name"}),
        ("PATCH", boss, {"email": "x@example.com"}), ("POST", boss + "/temporary-password", None),
        ("POST", boss + "/reset-mfa", None), ("POST", boss + "/lock", None), ("POST", boss + "/unlock", None),
        ("POST", boss + "/deactivate", None), ("POST", boss + "/activate", None),
        ("POST", boss + "/delete", {"reason": "x"}), ("DELETE", boss + "/sessions", None),
    ]  # fmt: skip
    before = admin.get(boss).json()
    for method, path, body in tries:
        r = helper.call(method, path, json=body)
        assert (r.status_code, r.json()["code"]) == (403, "master_admin_only"), path
    assert helper.post(boss + "/restore").status_code == 403
    after = admin.get(boss).json()  # still signed in, nothing changed
    before.pop("live_sessions"), after.pop("live_sessions")
    assert before == after
    refused = [e for e in admin.get(f"{boss}/activity").json() if e["action"] == "user.refused"]
    assert len(refused) == len(tries) and refused[-1]["details"] == {"attempted": "edit"}
    # Everything else is open, and a Master Admin can be viewed.
    for path in ("/users", boss, "/reports", "/settings", "/activity", "/mappings", "/performance/all"):
        assert helper.get(path).status_code == 200, path


def test_only_a_master_admin_makes_master_admins(admin, person):
    helper, employee = person("admin"), person()
    new = {"full_name": "Sam New", "username": "sam.new", "role": "master_admin"}
    assert helper.post("/users", new).json()["code"] == "master_admin_only"
    for who in (employee, helper):
        r = helper.call("PATCH", f"/users/{who.id}", json={"role": "master_admin"})
        assert r.status_code == 403
    listed = "Full name,Role\nSam New,Master Admin\nKim New,Admin\n"
    rows = upload(helper, "p.csv", listed).json()["rows"]
    assert rows[0]["errors"].keys() == {"role"} and not rows[1]["errors"]
    assert upload(helper, "p.csv", listed, save=True).status_code == 422
    assert {r["key"]: r["assignable"] for r in helper.get("/users").json()["roles"]} == {
        "employee": True, "admin": True, "master_admin": False,
    }  # fmt: skip
    # An Admin gives and removes the Admin role. A Master Admin gives any role.
    assert helper.call("PATCH", f"/users/{employee.id}", json={"role": "admin"}).status_code == 200
    assert helper.call("PATCH", f"/users/{employee.id}", json={"role": "employee"}).status_code == 200
    assert admin.call("PATCH", f"/users/{helper.id}", json={"role": "master_admin"}).status_code == 200


def test_admin_manages_other_admins_but_not_self(admin, person):
    a, b = person("admin"), person("admin")
    assert a.post(f"/users/{b.id}/lock").status_code == 200
    assert a.post(f"/users/{b.id}/delete", {"reason": "Left"}).status_code == 200
    for path, body in (("lock", None), ("deactivate", None), ("reset-mfa", None), ("delete", {"reason": "x"})):
        assert a.post(f"/users/{a.id}/{path}", body).status_code == 403
    assert person().post(f"/users/{a.id}/delete", {"reason": "x"}).status_code == 403


def test_deleting_an_account_keeps_history(admin, person, submit):
    gone, helper, heir = person(name="gone.person"), person("admin"), person()
    done = submit(gone, po="PO-1")
    path = f"/users/{gone.id}"
    assert helper.post(path + "/delete", {"reason": " "}).status_code == 422
    r = helper.post(path + "/delete", {"reason": "Left the company"})
    assert (r.status_code, r.json()["code"], r.json()["count"]) == (409, "unfinished_orders", 1)
    assert gone.get("/orders").status_code == 200  # nothing happened yet
    assert helper.post(path + "/delete", {"reason": "Left", "hand_to": str(gone.id)}).status_code == 409
    r = helper.post(path + "/delete", {"reason": "Left the company", "hand_to": str(heir.id)})
    assert r.status_code == 200 and r.json()["status"] == "deleted"

    # Signed out, no credentials left, and sign-in fails like an unknown account.
    assert gone.get("/orders").status_code == 401
    assert gone.sign_in().json() == gone.post("/auth/sign-in", {"username": "nobody", "password": "x"}).json()
    with transaction() as db:
        for table in ("user_credentials", "mfa_methods", "recovery_codes"):
            assert db.scalar(text(f"select count(*) from {table} where user_id = :u"), {"u": gone.id}) == 0
    # Hidden from the list, but name, orders and activity stay.
    data = helper.get("/users").json()
    assert str(gone.id) not in {u["id"] for u in data["users"]} and [u["id"] for u in data["deleted"]] == [str(gone.id)]
    assert heir.get(f"/orders/{done}").status_code == 200
    assert admin.get(f"/orders/{done}").json()["submitted_by"].startswith("Sample Person")
    assert "Left the company" in str(helper.get(path + "/activity").json())
    # The username is never used again, and nothing else can be done to the account.
    new = {"full_name": "Other Person", "username": "gone.person"}
    assert helper.post("/users", new).json()["code"] == "username_taken"
    for action in ("activate", "lock", "unlock", "temporary-password", "reset-mfa"):
        assert helper.post(f"{path}/{action}").json()["code"] == "deleted"
    # Only a Master Admin restores it, with a new password and authenticator.
    assert helper.post(path + "/restore").status_code == 403
    assert admin.post(path + "/restore").json()["status"] == "pending"
    assert helper.call("PATCH", path, json={"username": "another"}).status_code == 422
    gone.password = helper.post(path + "/temporary-password").json()["temporary_password"]
    assert gone.sign_in().json()["step"] == "change_password"
    gone.finish()


def test_last_master_admin_cannot_be_deleted(admin, person):
    other = person("master_admin")
    assert admin.post(f"/users/{other.id}/delete", {"reason": "Left"}).status_code == 200
    assert admin.post(f"/users/{admin.id}/delete", {"reason": "Left"}).status_code == 403
