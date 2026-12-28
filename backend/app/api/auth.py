from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response, UploadFile
from pydantic import BaseModel, Field, SecretStr

from ..core import audit, security
from ..core.config import get_settings
from ..core.permissions import permissions_of, role_label
from ..services import auth, profiles
from .deps import DB, From, SignedIn, SigningIn, clear_cookie, set_cookie

router = APIRouter(prefix="/auth", tags=["Sign-in"])


class Credentials(BaseModel):
    username: str = Field(max_length=100)
    password: SecretStr = Field(max_length=1000)


class NewPassword(BaseModel):
    current_password: SecretStr | None = Field(None, max_length=1000)
    new_password: SecretStr = Field(max_length=1000)


class Code(BaseModel):
    code: SecretStr = Field(max_length=40)


def _state(p: auth.Principal) -> dict:
    s = get_settings()
    state: dict[str, Any] = {"step": p.step, "csrf": security.csrf_token(p.token), "full_name": p.user.full_name}
    if p.step is auth.Step.DONE:
        state["user"] = {
            "id": p.user.id,
            "username": p.user.username,
            "full_name": p.user.full_name,
            "email": p.user.email,
            "role": p.user.role,
            "role_label": role_label(p.user.role),
            "permissions": sorted(permissions_of(p.user.role)),
            "last_login_at": p.user.last_login_at,
            "preferences": p.user.preferences,
            **profiles.avatar_out(p.user),
        }
        state["config"] = {
            "max_files": s.max_files_per_batch,
            "max_file_mb": s.max_file_mb,
            "idle_minutes": s.session_idle_minutes,
            "time_zone": s.business_timezone,
            "simulated": s.business_central_mode == "simulated",
        }
    return state


@router.post("/sign-in")
def sign_in(body: Credentials, response: Response, db: DB, origin: From):
    p, token = auth.sign_in(db, body.username, body.password.get_secret_value(), origin)
    set_cookie(response, token)
    return _state(p)


@router.get("/me")
def me(p: SigningIn):
    return _state(p)


@router.post("/password")
def change_password(body: NewPassword, response: Response, db: DB, p: SigningIn):
    if p.step not in (auth.Step.CHANGE_PASSWORD, auth.Step.DONE):
        raise auth.AppError(403, "wrong_step", "Finish the current sign-in step first.")
    current = body.current_password.get_secret_value() if body.current_password else None
    set_cookie(response, auth.change_password(db, p, current, body.new_password.get_secret_value()))
    return _state(p)


@router.post("/mfa/setup")
def mfa_setup(db: DB, p: SigningIn):
    secret, uri = auth.start_mfa_setup(db, p)
    return {"secret": secret, "uri": uri}


@router.post("/mfa/confirm")
def mfa_confirm(body: Code, response: Response, db: DB, p: SigningIn):
    token, codes = auth.confirm_mfa(db, p, body.code.get_secret_value())
    set_cookie(response, token)
    return {**_state(p), "recovery_codes": codes}


@router.post("/mfa/verify")
def mfa_verify(body: Code, response: Response, db: DB, p: SigningIn):
    if p.step is not auth.Step.MFA_CODE:
        raise auth.AppError(409, "wrong_step", "No code is needed now.")
    set_cookie(response, auth.verify_mfa(db, p, body.code.get_secret_value()))
    return _state(p)


@router.post("/mfa/recovery-codes")
def new_recovery_codes(body: Code, db: DB, p: SignedIn):
    return {"recovery_codes": auth.replace_recovery_codes(db, p, body.code.get_secret_value())}


class Color(BaseModel):
    color: int = Field(ge=0, lt=profiles.COLORS)


@router.put("/avatar/color", status_code=204)
def choose_color(body: Color, db: DB, p: SignedIn):
    profiles.set_color(db, p.user, body.color)


@router.put("/avatar/photo", status_code=204)
def choose_photo(file: UploadFile, db: DB, p: SignedIn):
    profiles.set_photo(db, p.user, file.file.read(profiles.MAX_IMAGE_BYTES + 1))


@router.post("/sign-out", status_code=204)
def sign_out(response: Response, db: DB, p: SigningIn):
    auth.end_sessions(db, p.user.id, "signed_out", actor=p.user.id, origin=p.origin, only=p.session.id)
    audit.record(db, "sign_out", actor=p.user.id, target=("user", p.user.id), origin=p.origin)
    db.commit()
    clear_cookie(response)


@router.get("/sessions")
def my_sessions(db: DB, p: SignedIn):
    return [
        {
            "id": s.id, "created_at": s.created_at, "last_seen_at": s.last_seen_at, "ip": s.ip,
            "user_agent": s.user_agent, "current": s.id == p.session.id,
        }
        for s in auth.live_sessions(db, p.user.id)
    ]  # fmt: skip


@router.delete("/sessions/{session_id}", status_code=204)
def end_my_session(session_id: UUID, db: DB, p: SignedIn):
    auth.end_sessions(db, p.user.id, "ended_by_user", actor=p.user.id, origin=p.origin, only=session_id)
    db.commit()
