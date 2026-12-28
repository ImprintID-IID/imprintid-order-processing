"""Sign-in, sessions, passwords and authenticator codes.

Sign-in is a short sequence. Which step comes next is worked out from stored facts on every
request, so a step can't be skipped by calling a later endpoint:

    password -> authenticator code (if set up) -> own password (if temporary)
             -> set up authenticator (if not set up) -> signed in
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..core import audit, security
from ..core.audit import Origin
from ..core.config import get_settings
from ..core.errors import AppError, invalid
from ..models import LoginThrottle, MfaMethod, RecoveryCode, User, UserCredential, UserSession


class Step(StrEnum):
    MFA_CODE = "mfa_code"
    CHANGE_PASSWORD = "change_password"  # noqa: S105
    MFA_SETUP = "mfa_setup"
    DONE = "done"


@dataclass
class Principal:
    user: User
    session: UserSession
    token: str
    step: Step
    origin: Origin


def now() -> datetime:
    return datetime.now(UTC)


def _sign_in_failed() -> AppError:
    # One text for unknown username, wrong password and locked, so none of them can be told apart.
    s = get_settings()
    return AppError(
        401,
        "sign_in_failed",
        "The username or password is incorrect, or the account is locked. "
        f"After {s.lock_threshold} failed tries, wait {s.lock_minutes} minutes or ask an Admin.",
    )


# ---- Failure counters ----
def _user_key(username: str) -> str:
    return security.keyed_hash("throttle-user", username)


def _mfa_key(user_id: UUID) -> str:
    return security.keyed_hash("throttle-mfa", str(user_id))


def _ip_key(ip: str | None) -> str:
    return security.keyed_hash("throttle-ip", ip or "unknown")


def _take_attempt(db: Session, key: str, limit: int) -> bool:
    """Count one attempt and say whether it may go ahead.

    The count is written before the password is checked, in one statement, so many requests at
    once can't get past the limit.
    """
    s, at = get_settings(), now()
    window = timedelta(minutes=s.lock_minutes)
    t = LoginThrottle
    fresh = or_(t.locked_until <= at, t.window_started_at <= at - window)
    count = case((fresh, 1), else_=t.failures + 1)
    row = db.execute(
        insert(t)
        .values(key=key, failures=1, window_started_at=at)
        .on_conflict_do_update(
            index_elements=[t.key],
            set_={
                "failures": count,
                "window_started_at": case((fresh, at), else_=t.window_started_at),
                "locked_until": case(
                    (fresh, None),
                    (t.locked_until.is_not(None), t.locked_until),
                    (t.failures + 1 >= limit, at + window),
                    else_=None,
                ),
            },
        )
        .returning(t.failures)
    ).scalar_one()
    db.commit()
    return row <= limit


def _clear_attempts(db: Session, key: str) -> None:
    db.execute(delete(LoginThrottle).where(LoginThrottle.key == key))


def _undo_attempt(db: Session, key: str) -> None:
    db.execute(
        update(LoginThrottle)
        .where(LoginThrottle.key == key, LoginThrottle.failures > 0)
        .values(failures=LoginThrottle.failures - 1, locked_until=None)
    )


def locked_until(db: Session, user: User) -> datetime | None:
    """End of a temporary lock caused by failed tries, for password or code."""
    keys = [_user_key(user.username), _mfa_key(user.id)]
    return db.scalar(
        select(func.max(LoginThrottle.locked_until)).where(
            LoginThrottle.key.in_(keys), LoginThrottle.locked_until > now()
        )
    )


def clear_lock(db: Session, user: User) -> None:
    _clear_attempts(db, _user_key(user.username))
    _clear_attempts(db, _mfa_key(user.id))


# ---- Sign-in ----
def sign_in(db: Session, username: str, password: str, origin: Origin) -> tuple[Principal, str]:
    s = get_settings()
    name = username.strip().casefold()[:100]
    user_key, ip_key = _user_key(name), _ip_key(origin.ip)
    ip_ok = _take_attempt(db, ip_key, s.ip_failure_limit)
    # A blocked address must not be able to lock other people's accounts.
    if not ip_ok:
        raise AppError(
            429,
            "too_many_attempts",
            f"Too many failed sign-ins from this network. Try again in {s.lock_minutes} minutes.",
            headers={"Retry-After": str(s.lock_minutes * 60)},
        )
    allowed = _take_attempt(db, user_key, s.lock_threshold)
    user = db.scalar(select(User).where(User.username == name))
    cred = user.credential if user else None
    # Always do the slow check, so a locked or unknown account answers no faster.
    matches = security.verify_password(cred.password_hash if cred else None, password)
    if not allowed or not matches or user is None or cred is None:
        audit.record(
            db,
            "sign_in.failed",
            target=("user", user.id) if user else None,
            origin=origin,
            reason="locked" if not allowed else "wrong_password" if user else "unknown_account",
        )
        db.commit()
        raise _sign_in_failed()

    _clear_attempts(db, user_key)
    _undo_attempt(db, ip_key)
    problem = None
    if user.status == "deactivated":
        problem = AppError(403, "deactivated", "Your account is deactivated. Contact an Admin.")
    elif user.locked_by_admin_at:
        problem = AppError(403, "locked_by_admin", "An Admin locked your account. Contact them to unlock it.")
    elif cred.must_change and cred.temporary_expires_at and cred.temporary_expires_at <= now():
        problem = AppError(403, "temporary_expired", "This temporary password has expired. Ask an Admin for a new one.")
    if problem:
        audit.record(db, "sign_in.refused", target=("user", user.id), origin=origin, reason=problem.code)
        db.commit()
        raise problem

    if security.needs_rehash(cred.password_hash):
        cred.password_hash = security.hash_password(password)
    token = security.new_token()
    session = UserSession(
        user_id=user.id,
        token_hash=security.token_hash(token),
        created_at=now(),
        last_seen_at=now(),
        ip=origin.ip,
        user_agent=origin.user_agent,
    )
    db.add(session)
    db.flush()
    principal = Principal(user, session, token, _next_step(user, session), origin)
    db.commit()
    return principal, token


def _next_step(user: User, session: UserSession) -> Step:
    has_mfa = user.mfa is not None and user.mfa.confirmed_at is not None
    if has_mfa and not session.mfa_verified_at:
        return Step.MFA_CODE
    if user.credential is None or user.credential.must_change:
        return Step.CHANGE_PASSWORD
    if not has_mfa:
        return Step.MFA_SETUP
    return Step.DONE


def _advance(db: Session, p: Principal) -> str:
    """After a finished step: replace the token, and activate the session if nothing is left."""
    p.token = security.new_token()
    p.session.token_hash = security.token_hash(p.token)
    db.flush()
    p.step = _next_step(p.user, p.session)
    if p.step is Step.DONE and not p.session.activated_at:
        p.session.activated_at = p.user.last_login_at = now()
        if p.user.status == "pending":
            p.user.status = "active"
        audit.record(db, "sign_in.success", actor=p.user.id, target=("user", p.user.id), origin=p.origin)
        _limit_sessions(db, p.user.id)
    db.commit()
    return p.token


def _live(user_id: UUID):
    s = get_settings()
    return (
        UserSession.user_id == user_id,
        UserSession.ended_at.is_(None),
        UserSession.activated_at.is_not(None),
        UserSession.last_seen_at > now() - timedelta(minutes=s.session_idle_minutes),
        UserSession.created_at > now() - timedelta(hours=s.session_max_hours),
    )


def _limit_sessions(db: Session, user_id: UUID) -> None:
    db.flush()
    keep = get_settings().max_sessions_per_user
    old = db.scalars(select(UserSession).where(*_live(user_id)).order_by(UserSession.activated_at.desc())).all()
    for session in old[keep:]:
        session.ended_at, session.end_reason = now(), "session_limit"
        audit.record(db, "session.ended", target=("user", user_id), reason="session_limit")


def resolve(db: Session, token: str | None, origin: Origin) -> Principal | None:
    """Find the live session for a cookie. Status, lock and role are read fresh every time."""
    if not token:
        return None
    s, at = get_settings(), now()
    session = db.scalar(select(UserSession).where(UserSession.token_hash == security.token_hash(token)))
    if session is None or session.ended_at:
        return None
    user = db.get(User, session.user_id)
    if user is None or user.status in ("deactivated", "deleted") or user.locked_by_admin_at:
        return None
    if session.activated_at:
        idle, longest = timedelta(minutes=s.session_idle_minutes), timedelta(hours=s.session_max_hours)
    else:
        idle = longest = timedelta(minutes=s.sign_in_step_minutes)
    if at - session.last_seen_at > idle or at - session.created_at > longest:
        session.ended_at, session.end_reason = at, "expired"
        db.commit()
        return None
    return Principal(user, session, token, _next_step(user, session), origin)


def touch(db: Session, p: Principal) -> None:
    """Record activity. Background refreshes don't call this, so an unattended screen signs out."""
    if now() - p.session.last_seen_at > timedelta(seconds=30):
        p.session.last_seen_at = now()
        db.commit()


# ---- Sessions ----
def live_sessions(db: Session, user_id: UUID) -> list[UserSession]:
    return list(db.scalars(select(UserSession).where(*_live(user_id)).order_by(UserSession.last_seen_at.desc())))


def end_sessions(
    db: Session,
    user_id: UUID,
    reason: str,
    *,
    actor: UUID | None,
    origin: Origin,
    only: UUID | None = None,
    keep: UUID | None = None,
) -> int:
    where = [UserSession.user_id == user_id, UserSession.ended_at.is_(None)]
    if only:
        where.append(UserSession.id == only)
    if keep:
        where.append(UserSession.id != keep)
    ended = db.execute(
        update(UserSession).where(*where).values(ended_at=now(), end_reason=reason).returning(UserSession.id)
    ).all()
    if ended:
        audit.record(
            db,
            "session.ended",
            actor=actor,
            target=("user", user_id),
            origin=origin,
            reason=reason,
            count=len(ended),
        )
    return len(ended)


# ---- Passwords ----
def set_temporary_password(db: Session, user: User) -> str:
    """Create a one-time password. The plain text exists only in the return value."""
    temporary = security.temporary_password()
    cred = user.credential or UserCredential(user=user)
    cred.password_hash = security.hash_password(temporary)
    cred.must_change = True
    cred.temporary_expires_at = now() + timedelta(hours=get_settings().temporary_password_hours)
    cred.changed_at = now()
    db.add(cred)
    return temporary


def change_password(db: Session, p: Principal, current: str | None, new: str) -> str:
    cred = p.user.credential
    assert cred is not None
    first = p.step is Step.CHANGE_PASSWORD
    if not first:
        key = _user_key(p.user.username)
        if not _take_attempt(db, key, get_settings().lock_threshold):
            raise AppError(429, "too_many_attempts", "Too many failed tries. Wait 15 minutes and try again.")
        if not security.verify_password(cred.password_hash, current or ""):
            raise invalid("This isn’t your current password.", field="current_password")
        _clear_attempts(db, key)
    if problem := security.password_problem(new, p.user.username, p.user.full_name):
        raise invalid(problem, field="new_password")
    if security.verify_password(cred.password_hash, new):
        raise invalid("Choose a password that’s different from the current one.", field="new_password")
    cred.password_hash = security.hash_password(new)
    cred.must_change, cred.temporary_expires_at, cred.changed_at = False, None, now()
    audit.record(db, "account.credentials_changed", actor=p.user.id, target=("user", p.user.id), origin=p.origin)
    end_sessions(db, p.user.id, "password_changed", actor=p.user.id, origin=p.origin, keep=p.session.id)
    return _advance(db, p)


# ---- Authenticator app ----
def start_mfa_setup(db: Session, p: Principal) -> tuple[str, str]:
    if p.step is not Step.MFA_SETUP:
        raise AppError(409, "wrong_step", "An authenticator app is already set up for this account.")
    method = p.user.mfa
    if method is None:
        method = MfaMethod(user=p.user)
        db.add(method)
    secret = security.new_totp_secret()
    method.secret_encrypted = security.encrypt(secret, str(p.user.id))
    method.confirmed_at = method.last_used_step = None
    db.commit()
    return security.totp_text(secret), security.totp_uri(secret, p.user.username)


def _locked_method(db: Session, user_id: UUID) -> MfaMethod | None:
    return db.scalar(
        select(MfaMethod)
        .where(MfaMethod.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _check_code(db: Session, p: Principal, code: str) -> str:
    """Accept an authenticator or recovery code once. Returns which kind it was."""
    key = _mfa_key(p.user.id)
    if not _take_attempt(db, key, get_settings().lock_threshold):
        audit.record(db, "mfa.failed", target=("user", p.user.id), origin=p.origin, reason="locked")
        db.commit()
        raise AppError(429, "too_many_attempts", "Too many wrong codes. Wait 15 minutes or ask an Admin.")
    digits = "".join(code.split())
    kind = None
    method = _locked_method(db, p.user.id)
    if method and digits.isascii() and digits.isdigit() and len(digits) == 6:
        step = security.totp_match(
            security.decrypt(method.secret_encrypted, str(p.user.id)), digits, method.last_used_step
        )
        if step:
            method.last_used_step, kind = step, "app"
    elif method and method.confirmed_at:
        used = db.execute(
            update(RecoveryCode)
            .where(
                RecoveryCode.user_id == p.user.id,
                RecoveryCode.code_hash == security.recovery_hash(p.user.id, code),
                RecoveryCode.used_at.is_(None),
            )
            .values(used_at=now())
            .returning(RecoveryCode.id)
        ).first()
        kind = "recovery" if used else None
    if kind is None:
        audit.record(db, "mfa.failed", target=("user", p.user.id), origin=p.origin, reason="wrong_code")
        db.commit()
        raise invalid("That code isn’t valid or was already used. Try the next one.", "wrong_code", field="code")
    _clear_attempts(db, key)
    return kind


def verify_mfa(db: Session, p: Principal, code: str) -> str:
    kind = _check_code(db, p, code)
    p.session.mfa_verified_at = now()
    if kind == "recovery":
        audit.record(db, "mfa.backup_used", actor=p.user.id, target=("user", p.user.id), origin=p.origin)
    return _advance(db, p)


def confirm_mfa(db: Session, p: Principal, code: str) -> tuple[str, list[str]]:
    if p.step is not Step.MFA_SETUP or p.user.mfa is None:
        raise AppError(409, "wrong_step", "Start the authenticator setup again.")
    _check_code(db, p, code)
    p.user.mfa.confirmed_at = p.session.mfa_verified_at = now()
    codes = _new_recovery_codes(db, p.user.id)
    audit.record(db, "mfa.enabled", actor=p.user.id, target=("user", p.user.id), origin=p.origin)
    return _advance(db, p), codes


def _new_recovery_codes(db: Session, user_id: UUID) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user_id))
    codes = security.recovery_codes()
    db.add_all(RecoveryCode(user_id=user_id, code_hash=security.recovery_hash(user_id, c)) for c in codes)
    return codes


def replace_recovery_codes(db: Session, p: Principal, code: str) -> list[str]:
    _check_code(db, p, code)
    codes = _new_recovery_codes(db, p.user.id)
    audit.record(db, "mfa.backup_codes_replaced", actor=p.user.id, target=("user", p.user.id), origin=p.origin)
    db.commit()
    return codes


def remove_mfa(db: Session, user: User) -> None:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    db.execute(delete(MfaMethod).where(MfaMethod.user_id == user.id))
    db.expire(user, ["mfa"])
