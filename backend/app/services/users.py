"""Account management by Admins and Master Admins.

An Admin manages Employees and other Admins. Only a Master Admin may change a Master Admin or make
someone one. Deleting closes an account for good but keeps the row, so history stays complete.
"""

import csv
import io
import re
import unicodedata
import zipfile
from typing import Any
from uuid import UUID

from openpyxl import load_workbook
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core import audit
from ..core.audit import Origin
from ..core.errors import AppError, conflict, invalid, not_found
from ..core.permissions import MASTER_ADMIN, ROLES, may_manage, role_label
from ..models import Notification, User
from . import auth, orders

USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{2,29}")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")
MAX_IMPORT_ROWS = 500
_COLUMNS = {
    "name": "full_name", "full name": "full_name", "full_name": "full_name", "employee name": "full_name",
    "username": "username", "user name": "username",
    "email": "email", "work email": "email", "contact email": "email",
    "role": "role",
}  # fmt: skip


def suggest_username(full_name: str) -> str:
    plain = unicodedata.normalize("NFD", full_name.lower()).encode("ascii", "ignore").decode()
    return ".".join(re.sub(r"[^a-z0-9 ]", "", plain).split())[:30]


def get(db: Session, user_id: UUID, *, lock: bool = False) -> User:
    query = select(User).where(User.id == user_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    user = db.scalar(query)
    if user is None:
        raise not_found("user")
    return user


def _clean(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    name = " ".join(str(data.get("full_name") or "").split())
    username = str(data.get("username") or "").strip().lower() or suggest_username(name)
    email = str(data.get("email") or "").strip().lower() or None
    role = str(data.get("role") or "employee").strip().lower().replace(" ", "_")
    errors = {}
    if not 2 <= len(name) <= 120:
        errors["full_name"] = "Enter the person’s full name."
    if not USERNAME.fullmatch(username):
        errors["username"] = "Use 3 to 30 letters, numbers, dots, dashes or underscores."
    if email and (len(email) > 254 or not EMAIL.fullmatch(email)):
        errors["email"] = "Enter a full email address, or leave it empty."
    if role not in ROLES:
        errors["role"] = "Use " + ", ".join(label for label, _ in ROLES.values()) + "."
    return {"full_name": name, "username": username, "email": email, "role": role}, errors


def _refuse(db: Session, actor: User, origin: Origin, attempted: str, target: UUID | None, message: str) -> AppError:
    """Undo everything, keep a record of the attempt, and return the error to raise."""
    db.rollback()
    audit.record(
        db, "user.refused", actor=actor.id, target=("user", target) if target else None, origin=origin,
        attempted=attempted,
    )  # fmt: skip
    db.commit()
    return AppError(403, "master_admin_only", message)


def _check_rank(db: Session, user: User, actor: User, origin: Origin, attempted: str) -> None:
    if not may_manage(actor.role, user.role):
        message = "Only a Master Admin can change a Master Admin’s account."
        raise _refuse(db, actor, origin, attempted, user.id, message)


def manageable(db: Session, user_id: UUID, attempted: str, *, actor: User, origin: Origin) -> User:
    """The account, locked for a change, once it's clear that this person may change it."""
    user = get(db, user_id, lock=True)
    _check_rank(db, user, actor, origin, attempted)
    if user.status == "deleted":
        raise conflict("This account was deleted. A Master Admin can restore it.", "deleted")
    return user


GRANT = "Only a Master Admin can make someone a Master Admin."


def create(db: Session, data: dict[str, Any], *, actor: User, origin: Origin) -> tuple[User, str]:
    """Create one account and its temporary password, shown to the admin once."""
    values, errors = _clean(data)
    if errors:
        raise invalid("Check the highlighted fields.", fields=errors)
    if not may_manage(actor.role, values["role"]):
        raise _refuse(db, actor, origin, "create_master_admin", None, GRANT)
    user = User(**values, created_by=actor.id)
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        message = "This username is already taken."
        raise conflict(message, "username_taken", fields={"username": message}) from exc
    temporary = auth.set_temporary_password(db, user)
    target = ("user", user.id)
    audit.record(db, "user.created", actor=actor.id, target=target, origin=origin, role=user.role)
    audit.record(db, "user.temporary_issued", actor=actor.id, target=target, origin=origin)
    db.commit()
    return user, temporary


# ---- Bulk import ----
def _read_rows(filename: str, data: bytes) -> list[list[str]]:
    if filename.lower().endswith(".xlsx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 20 * 1024 * 1024:
                    raise invalid("This workbook is too large to import.")
            sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
            rows = sheet.iter_rows(max_row=MAX_IMPORT_ROWS + 2, max_col=20, values_only=True)
            return [["" if c is None else str(c).strip() for c in row] for row in rows]
        except (zipfile.BadZipFile, KeyError, ValueError, IndexError) as exc:
            raise invalid("This Excel file can’t be read. Save it again as .xlsx, or use CSV.") from exc
    if not filename.lower().endswith(".csv"):
        raise invalid("Use a .csv or .xlsx file.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text))]
    except csv.Error as exc:
        raise invalid("This CSV file can’t be read.") from exc


def read_import(db: Session, filename: str, data: bytes, *, actor: User) -> list[dict[str, Any]]:
    """Check every row and return it with its errors. Saves nothing."""
    rows = [r for r in _read_rows(filename, data) if any(r)]
    if len(rows) < 2:
        raise invalid("The file needs a header row and at least one person.")
    header = [h.lower().strip() for h in rows[0]]
    if any(re.search(r"pass|pwd|secret|pin\b", h) for h in header):
        raise invalid(
            "Remove the password column. Passwords must never be kept in a file. "
            "The system creates a temporary one for each person.",
            "password_column",
        )
    fields = [_COLUMNS.get(h) for h in header]
    if "full_name" not in fields:
        raise invalid("The file needs a “Full name” column. Username, Email and Role are optional.")
    if len(rows) - 1 > MAX_IMPORT_ROWS:
        raise invalid(f"Import at most {MAX_IMPORT_ROWS} people at a time.")
    checked = []
    for number, row in enumerate(rows[1:], start=2):
        raw = {f: v for f, v in zip(fields, row, strict=False) if f}
        values, errors = _clean(raw)
        if not may_manage(actor.role, values["role"]):
            errors["role"] = GRANT
        checked.append({"row": number, **values, "errors": errors})
    names = [r["username"] for r in checked]
    taken = set(db.scalars(select(User.username).where(User.username.in_(names))))
    for r in checked:
        if "username" in r["errors"]:
            continue
        if r["username"] in taken:
            r["errors"]["username"] = "This username is already taken."
        elif names.count(r["username"]) > 1:
            r["errors"]["username"] = "This username appears more than once in the file."
    return checked


def run_import(db: Session, filename: str, data: bytes, *, actor: User, origin: Origin) -> list[User]:
    """Create all accounts or none. They have no password until an admin issues one at handover."""
    rows = read_import(db, filename, data, actor=actor)
    if any(r["errors"] for r in rows):
        raise invalid("Fix the rows with errors, then import the file again.", "import_errors", rows=rows)
    users = [User(**{k: r[k] for k in ("full_name", "username", "email", "role")}, created_by=actor.id) for r in rows]
    db.add_all(users)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict("A username was taken while importing. Check the file again.") from exc
    for user in users:
        audit.record(
            db,
            "user.created",
            actor=actor.id,
            target=("user", user.id),
            origin=origin,
            role=user.role,
            via="import",
        )
    db.commit()
    return users


# ---- Changes ----
def _guard_last_admin(db: Session, user: User) -> None:
    """Lock all active admins first, so two admins can't remove each other at the same moment."""
    admins = db.scalars(
        select(User.id)
        .where(User.role == MASTER_ADMIN, User.status == "active", User.locked_by_admin_at.is_(None))
        .order_by(User.id)
        .with_for_update()
    ).all()
    if user.id in admins and len(admins) < 2:
        raise conflict("This is the last active Master Admin. Make someone else a Master Admin first.", "last_admin")


def _not_self(user: User, actor: User, what: str) -> None:
    if user.id == actor.id:
        raise AppError(403, "own_account", f"You can’t {what} your own account. Ask another {role_label(actor.role)}.")


def edit(db: Session, user_id: UUID, data: dict[str, Any], *, actor: User, origin: Origin) -> User:
    new_role = data.get("role")
    candidate = get(db, user_id)
    _check_rank(db, candidate, actor, origin, "edit")
    if new_role and new_role != MASTER_ADMIN and candidate.role == MASTER_ADMIN:
        _guard_last_admin(db, candidate)
    user = manageable(db, user_id, "edit", actor=actor, origin=origin)
    merged = {f: data[f] if f in data else getattr(user, f) for f in ("full_name", "username", "email", "role")}
    values, errors = _clean(merged)
    if values["username"] != user.username and (user.status != "pending" or user.last_login_at):
        errors["username"] = "A username can’t change after the first sign-in, so history stays clear."
    if errors:
        raise invalid("Check the highlighted fields.", fields=errors)
    changes = {k: [getattr(user, k), v] for k, v in values.items() if getattr(user, k) != v}
    if "role" in changes:
        _not_self(user, actor, "change the role of")
        if not may_manage(actor.role, values["role"]):
            raise _refuse(db, actor, origin, "make_master_admin", user.id, GRANT)
    for key, value in values.items():
        setattr(user, key, value)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        message = "This username is already taken."
        raise conflict(message, "username_taken", fields={"username": message}) from exc
    if changes:
        action = "user.role_changed" if "role" in changes else "user.edited"
        audit.record(db, action, actor=actor.id, target=("user", user.id), origin=origin, changes=changes)
    if "role" in changes:
        auth.end_sessions(db, user.id, "role_changed", actor=actor.id, origin=origin)
        _tell(db, user, f"Your role is now {role_label(user.role)}.")
    db.commit()
    return user


def issue_temporary(db: Session, user_id: UUID, *, actor: User, origin: Origin) -> tuple[User, str]:
    """First password for an imported account, or a reset. The old password stops working at once."""
    user = manageable(db, user_id, "reset_password", actor=actor, origin=origin)
    _not_self(user, actor, "reset")
    if user.status == "deactivated":
        raise conflict("Reactivate this account before resetting its password.")
    first = user.credential is None
    temporary = auth.set_temporary_password(db, user)
    auth.clear_lock(db, user)
    auth.end_sessions(db, user.id, "reset", actor=actor.id, origin=origin)
    audit.record(
        db,
        "user.temporary_issued" if first else "user.credentials_reset",
        actor=actor.id,
        target=("user", user.id),
        origin=origin,
    )
    if not first:
        _tell(
            db,
            user,
            f"{actor.full_name} reset your password. If you didn’t ask for this, tell an Admin.",
        )
    db.commit()
    return user, temporary


def set_status(db: Session, user_id: UUID, action: str, *, actor: User, origin: Origin) -> User:
    """activate, deactivate, lock or unlock."""
    if action in ("deactivate", "lock"):
        candidate = get(db, user_id)
        _check_rank(db, candidate, actor, origin, action)
        _not_self(candidate, actor, action)
        if candidate.role == MASTER_ADMIN:
            _guard_last_admin(db, candidate)
    user = manageable(db, user_id, action, actor=actor, origin=origin)
    if action == "deactivate":
        if user.status == "deactivated":
            return user
        user.status = "deactivated"
    elif action == "activate":
        if user.status != "deactivated":
            return user
        user.status = "active" if user.last_login_at else "pending"
        # After time away, the old password isn't trusted.
        if user.credential:
            user.credential.must_change = True
            user.credential.temporary_expires_at = auth.now()
    elif action == "lock":
        user.locked_by_admin_at = user.locked_by_admin_at or auth.now()
    else:
        user.locked_by_admin_at = None
        auth.clear_lock(db, user)
    if action in ("deactivate", "lock"):
        auth.end_sessions(db, user.id, action, actor=actor.id, origin=origin)
    audit.record(db, f"user.{action}", actor=actor.id, target=("user", user.id), origin=origin)
    db.commit()
    return user


def delete(db: Session, user_id: UUID, reason: str, hand_to: UUID | None, *, actor: User, origin: Origin) -> User:
    """Close an account for good. Name, orders and history stay, and the username is never used again."""
    reason = " ".join(reason.split())
    if not reason:
        raise invalid("Enter a reason.", field="reason")
    candidate = get(db, user_id)
    _check_rank(db, candidate, actor, origin, "delete")
    _not_self(candidate, actor, "delete")
    if candidate.role == MASTER_ADMIN:
        _guard_last_admin(db, candidate)
    user = manageable(db, user_id, "delete", actor=actor, origin=origin)
    if unfinished := orders.unfinished_of(db, user.id):
        if hand_to is None or hand_to == user.id:
            message = f"{user.full_name} has unfinished orders. Choose who takes them over."
            raise conflict(message, "unfinished_orders", count=len(unfinished))
        orders.hand_over_all(db, actor, unfinished, hand_to, origin=origin)
    user.status = "deleted"
    user.locked_by_admin_at = None
    auth.clear_lock(db, user)
    auth.end_sessions(db, user.id, "delete", actor=actor.id, origin=origin)
    auth.remove_mfa(db, user)
    if user.credential:
        db.delete(user.credential)
    audit.record(
        db, "user.deleted", actor=actor.id, target=("user", user.id), origin=origin,
        reason=reason, orders_handed_over=len(unfinished),
    )  # fmt: skip
    db.commit()
    db.refresh(user)
    return user


def restore(db: Session, user_id: UUID, *, actor: User, origin: Origin) -> User:
    """Undo a deletion. The person starts again with a new temporary password and authenticator."""
    user = get(db, user_id, lock=True)
    if user.status != "deleted":
        return user
    user.status = "pending"
    audit.record(db, "user.restored", actor=actor.id, target=("user", user.id), origin=origin)
    db.commit()
    return user


def end_sessions(db: Session, user_id: UUID, only: UUID | None, *, actor: User, origin: Origin) -> int:
    manageable(db, user_id, "end_sessions", actor=actor, origin=origin)
    ended = auth.end_sessions(db, user_id, "ended_by_admin", actor=actor.id, origin=origin, only=only)
    db.commit()
    return ended


def reset_mfa(db: Session, user_id: UUID, *, actor: User, origin: Origin) -> User:
    user = manageable(db, user_id, "reset_authenticator", actor=actor, origin=origin)
    _not_self(user, actor, "reset the authenticator of")
    auth.remove_mfa(db, user)
    auth.clear_lock(db, user)
    auth.end_sessions(db, user.id, "mfa_reset", actor=actor.id, origin=origin)
    audit.record(db, "mfa.reset", actor=actor.id, target=("user", user.id), origin=origin)
    _tell(
        db,
        user,
        f"{actor.full_name} removed your authenticator app. If you didn’t ask for this, tell an Admin.",
    )
    db.commit()
    return user


def _tell(db: Session, user: User, text: str) -> None:
    db.add(Notification(user_id=user.id, kind="account", text=text))


def display_status(db: Session, user: User) -> str:
    if user.status in ("deactivated", "deleted"):
        return user.status
    if user.locked_by_admin_at or auth.locked_until(db, user):
        return "locked"
    return user.status


def active_admins(db: Session) -> int:
    in_use = User.status.in_(["pending", "active"])
    return db.scalar(select(func.count()).select_from(User).where(User.role == MASTER_ADMIN, in_use)) or 0
