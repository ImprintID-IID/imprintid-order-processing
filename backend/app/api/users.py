from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..core.errors import invalid, not_found
from ..core.permissions import ROLES, P, may_manage, permissions_of, role_label
from ..models import User, UserAvatar
from ..services import auth, profiles, users
from .activity import Limit, person_history
from .deps import DB, From, SignedIn, needs

router = APIRouter(prefix="/users", tags=["User management"])
Admin = Annotated[User, Depends(needs(P.USERS_MANAGE))]


class NewUser(BaseModel):
    full_name: str = Field(max_length=200)
    username: str = Field("", max_length=100)
    email: str | None = Field(None, max_length=300)
    role: str = Field("employee", max_length=40)


class UserChanges(BaseModel):
    full_name: str | None = Field(None, max_length=200)
    username: str | None = Field(None, max_length=100)
    email: str | None = Field(None, max_length=300)
    role: str | None = Field(None, max_length=40)


def user_out(db: DB, u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "full_name": u.full_name,
        "email": u.email,
        "role": u.role,
        "role_label": role_label(u.role),
        "status": users.display_status(db, u),
        "locked_by_admin": u.locked_by_admin_at is not None,
        "locked_until": auth.locked_until(db, u),
        "has_password": u.credential is not None,
        "must_change_password": bool(u.credential and u.credential.must_change),
        "temporary_expires_at": u.credential.temporary_expires_at if u.credential else None,
        "mfa_enabled": bool(u.mfa and u.mfa.confirmed_at),
        "sessions": len(auth.live_sessions(db, u.id)),
        "last_login_at": u.last_login_at,
        "created_at": u.created_at,
        **profiles.avatar_out(u),
    }


@router.get("")
def list_users(db: DB, admin: Admin):
    rows = db.scalars(select(User).order_by(User.full_name)).all()
    roles = [
        {"key": key, "label": label, "assignable": may_manage(admin.role, key)} for key, (label, _) in ROLES.items()
    ]
    return {
        "users": [user_out(db, u) for u in rows if u.status != "deleted"],
        "deleted": [user_out(db, u) for u in rows if u.status == "deleted"],
        "roles": roles,
    }


@router.post("", status_code=201)
def create_user(body: NewUser, db: DB, admin: Admin, origin: From):
    user, temporary = users.create(db, body.model_dump(), actor=admin, origin=origin)
    return {"user": user_out(db, user), "temporary_password": temporary}


@router.post("/import")
def import_users(file: UploadFile, db: DB, admin: Admin, origin: From, save: bool = False):
    """Check a CSV or Excel file. With save=true, create every account or none."""
    data = file.file.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise invalid("The file is larger than 1 MB.")
    name = file.filename or ""
    if not save:
        return {"rows": users.read_import(db, name, data, actor=admin)}
    created = users.run_import(db, name, data, actor=admin, origin=origin)
    return {"created": [user_out(db, u) for u in created]}


@router.get("/{user_id}")
def one_user(user_id: UUID, db: DB, admin: Admin):
    user = users.get(db, user_id)
    sessions = [
        {
            "id": s.id,
            "created_at": s.created_at,
            "last_seen_at": s.last_seen_at,
            "ip": s.ip,
            "user_agent": s.user_agent,
        }
        for s in auth.live_sessions(db, user.id)
    ]
    return {**user_out(db, user), "live_sessions": sessions}


@router.patch("/{user_id}")
def edit_user(user_id: UUID, body: UserChanges, db: DB, admin: Admin, origin: From):
    return user_out(db, users.edit(db, user_id, body.model_dump(exclude_unset=True), actor=admin, origin=origin))


@router.post("/{user_id}/temporary-password")
def temporary_password(user_id: UUID, db: DB, admin: Admin, origin: From):
    user, temporary = users.issue_temporary(db, user_id, actor=admin, origin=origin)
    return {"user": user_out(db, user), "temporary_password": temporary}


def _status(action: str):
    def endpoint(user_id: UUID, db: DB, admin: Admin, origin: From):
        return user_out(db, users.set_status(db, user_id, action, actor=admin, origin=origin))

    return endpoint


for _action in ("activate", "deactivate", "lock", "unlock"):
    router.add_api_route(f"/{{user_id}}/{_action}", _status(_action), methods=["POST"], name=f"{_action}_user")


@router.post("/{user_id}/reset-mfa")
def reset_mfa(user_id: UUID, db: DB, admin: Admin, origin: From):
    return user_out(db, users.reset_mfa(db, user_id, actor=admin, origin=origin))


@router.delete("/{user_id}/sessions")
def end_sessions(user_id: UUID, db: DB, admin: Admin, origin: From, session_id: UUID | None = None):
    return {"ended": users.end_sessions(db, user_id, session_id, actor=admin, origin=origin)}


class Deletion(BaseModel):
    reason: str = Field(max_length=300)
    hand_to: UUID | None = None


@router.post("/{user_id}/delete")
def delete_user(user_id: UUID, body: Deletion, db: DB, admin: Admin, origin: From):
    """Close the account for good. Unfinished orders go to `hand_to`."""
    return user_out(db, users.delete(db, user_id, body.reason, body.hand_to, actor=admin, origin=origin))


@router.post("/{user_id}/restore")
def restore_user(user_id: UUID, db: DB, admin: Annotated[User, Depends(needs(P.USERS_RESTORE))], origin: From):
    return user_out(db, users.restore(db, user_id, actor=admin, origin=origin))


@router.get("/{user_id}/activity")
def user_activity(
    user_id: UUID, db: DB, admin: Admin, start: date | None = None, end: date | None = None,
    before: int | None = None, limit: Limit = 50,
):  # fmt: skip
    users.get(db, user_id)
    return person_history(db, user_id, start, end, before, limit)


@router.get("/{user_id}/photo")
def photo(user_id: UUID, db: DB, p: SignedIn):
    """A person sees their own picture. Managers see everyone's."""
    if user_id != p.user.id and P.USERS_MANAGE not in permissions_of(p.user.role):
        raise not_found("picture")
    avatar = db.get(UserAvatar, user_id)
    if avatar is None or avatar.image is None:
        raise not_found("picture")
    return Response(avatar.image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
