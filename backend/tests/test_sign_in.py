import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, text

from app.core import audit, security
from app.core.db import engine, transaction
from app.models import UserCredential, UserSession

from .conftest import GOOD


def test_first_sign_in_requires_own_password_then_authenticator(person):
    p = person(signed_in=False)
    temporary = p.password
    assert p.sign_in().json()["step"] == "change_password"
    assert p.get("/orders").json()["code"] == "sign_in_unfinished"
    assert p.post("/auth/mfa/setup").status_code == 409  # steps can't be skipped
    assert p.post("/auth/password", {"new_password": temporary}).status_code == 422
    assert p.post("/auth/password", {"new_password": GOOD}).json()["step"] == "mfa_setup"
    assert p.get("/orders").status_code == 403
    p.finish()
    assert p.get("/orders").status_code == 200
    assert p.sign_in(temporary).status_code == 401  # single use


def test_rfc6238_codes():
    secret = b"12345678901234567890"
    assert security.totp_at(secret, 59 // 30) == "287082"
    assert security.totp_at(secret, 1111111109 // 30) == "081804"


def test_unknown_wrong_and_locked_look_the_same(person):
    p = person()
    unknown = p.post("/auth/sign-in", {"username": "nobody", "password": GOOD})
    wrong = p.sign_in("wrong password here")
    for _ in range(4):
        p.sign_in("wrong password here")
    locked = p.sign_in()  # the right password, while locked
    assert unknown.status_code == wrong.status_code == locked.status_code == 401
    assert unknown.json() == wrong.json() == locked.json()


def test_lock_holds_under_parallel_guessing(person, monkeypatch):
    p = person(signed_in=False)
    checked = []
    real = security.verify_password

    def slow(stored, password):
        checked.append(1)
        return real(stored, password)

    monkeypatch.setattr(security, "verify_password", slow)
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(lambda i: p.sign_in(f"guess number {i}"), range(20)))
    assert p.sign_in().status_code == 401
    with transaction() as db:
        reasons = db.execute(text("select details->>'reason' from audit_events where action='sign_in.failed'")).all()
    assert sum(r[0] == "wrong_password" for r in reasons) <= 5


def test_many_accounts_from_one_address_are_limited(person, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "ip_failure_limit", 6)
    p = person(signed_in=False)
    codes = [p.post("/auth/sign-in", {"username": f"n{i}", "password": "x"}).status_code for i in range(8)]
    assert codes[:6] == [401] * 6 and codes[6:] == [429] * 2


def test_successful_sign_ins_do_not_use_up_the_address_limit(person, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "ip_failure_limit", 2)
    p = person(signed_in=False)
    assert [p.sign_in().status_code for _ in range(5)] == [200] * 5


def test_code_works_once_and_wrong_codes_lock(person):
    p = person()
    code = p.code()
    p.sign_in()
    assert p.step == "mfa_code"
    assert p.post("/auth/mfa/verify", {"code": code}).status_code == 200
    p.sign_in()
    assert p.post("/auth/mfa/verify", {"code": code}).status_code == 422
    for _ in range(4):
        p.post("/auth/mfa/verify", {"code": "000000"})
    assert p.post("/auth/mfa/verify", {"code": p.code()}).status_code == 429
    assert p.sign_in().status_code == 200  # the password alone doesn't clear that lock
    assert p.post("/auth/mfa/verify", {"code": p.code()}).status_code == 429


def test_recovery_code_works_once(person):
    p = person()
    codes = p.post("/auth/mfa/recovery-codes", {"code": p.code()}).json()["recovery_codes"]
    assert len(set(codes)) == 10
    p.sign_in()
    assert p.post("/auth/mfa/verify", {"code": codes[0].lower()}).json()["step"] == "done"
    p.sign_in()
    assert p.post("/auth/mfa/verify", {"code": codes[0]}).status_code == 422


@pytest.mark.parametrize("bad", ["short", "aaaaaaaaaaaaaaaa", "qwertyuiop123", "abcabcabcabcabc", "x" * 200])
def test_weak_passwords_are_refused(person, bad):
    p = person(signed_in=False)
    p.sign_in()
    assert p.post("/auth/password", {"new_password": bad}).status_code == 422


def test_changing_password_ends_other_sessions(person):
    p = person()
    first_cookies = dict(p.http.cookies)
    p.sign_in()
    p.finish()
    new = "another long phrase here"
    assert p.post("/auth/password", {"current_password": "wrong", "new_password": new}).status_code == 422
    assert p.post("/auth/password", {"current_password": GOOD, "new_password": new}).status_code == 200
    assert p.get("/orders").status_code == 200
    p.http.cookies.clear()
    p.http.cookies.update(first_cookies)
    assert p.get("/orders").status_code == 401


def test_old_token_stops_working_after_each_step(person):
    p = person(signed_in=False)
    p.sign_in()
    before = dict(p.http.cookies)
    p.finish()
    p.http.cookies.clear()
    p.http.cookies.update(before)
    assert p.get("/auth/me").status_code == 401


def test_csrf_and_foreign_origin_are_refused(employee):
    good, employee.csrf = employee.csrf, "wrong"
    assert employee.post("/auth/sign-out").json()["code"] == "csrf"
    employee.csrf = good
    r = employee.post("/auth/sign-out", headers={"origin": "https://evil.example"})
    assert r.json()["code"] == "origin"
    assert employee.post("/auth/sign-out", headers={"origin": "https://testserver"}).status_code == 204
    assert employee.get("/orders").status_code == 401


def test_cookie_flags(person):
    p = person(signed_in=False)
    header = p.sign_in().headers["set-cookie"].lower()
    assert header.startswith("__host-") and all(f in header for f in ("httponly", "secure", "samesite=strict"))


def test_idle_and_maximum_time(employee):
    def age(column, minutes):
        with transaction() as db:
            db.execute(text(f"update user_sessions set {column} = now() - interval '{minutes} minutes'"))

    age("last_seen_at", 20)
    assert employee.get("/orders", headers={"x-background": "1"}).status_code == 200
    age("last_seen_at", 31)
    assert employee.get("/orders").status_code == 401
    employee.sign_in()
    employee.finish()
    age("created_at", 12 * 60 + 1)
    assert employee.get("/orders").status_code == 401


def test_third_sign_in_ends_the_oldest(employee):
    first = dict(employee.http.cookies)
    for _ in range(2):
        employee.http.cookies.clear()
        employee.sign_in()
        employee.finish()
    employee.http.cookies.clear()
    employee.http.cookies.update(first)
    assert employee.get("/orders").status_code == 401


def test_nothing_secret_is_stored_or_logged(person, capfd):
    p = person()
    p.sign_in("a wrong typed password")
    p.post("/auth/sign-in", {"username": ["not text"], "password": "leaky-value-123"})
    r = p.post("/auth/sign-in", {"username": "x" * 200, "password": "leaky-value-123"})
    assert r.status_code == 422 and "leaky" not in r.text
    with transaction() as db:
        cred = db.scalars(select(UserCredential)).one()
        assert cred.password_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
        tokens = db.scalars(select(UserSession.token_hash)).all()
        assert all(v not in tokens for v in dict(p.http.cookies).values())
        history = json.dumps([list(map(str, r)) for r in db.execute(text("select * from audit_events"))])
        mfa = db.execute(text("select secret_encrypted from mfa_methods")).scalar_one()
    logs = capfd.readouterr().out
    for secret in (GOOD, "a wrong typed password", "leaky-value", security.totp_text(p.secret)):
        assert secret not in history and secret not in logs
    assert p.secret not in bytes(mfa)
    with transaction() as db, pytest.raises(ValueError):
        audit.record(db, "x", new_password="oops")


def test_audit_history_cannot_be_changed(employee):
    for statement in ("update audit_events set action='x'", "delete from audit_events", "truncate audit_events"):
        with pytest.raises(Exception, match="add-only"), engine().begin() as c:
            c.execute(text(statement))


def test_no_public_registration(person):
    p = person(signed_in=False)
    paths = {r.path for r in __import__("app.main", fromlist=["app"]).app.routes if hasattr(r, "path")}
    assert not [x for x in paths if "register" in x or "signup" in x or "forgot" in x]
    assert p.post("/users", {"full_name": "New Person"}).status_code == 401


def test_clock_uses_current_step():
    assert security.totp_match(b"s" * 20, security.totp_at(b"s" * 20, int(time.time()) // 30), None)
