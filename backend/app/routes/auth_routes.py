from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from .. import config, db
from ..auth import (audit, check_password, client_ip, current_account, end_session, get_conn, hash_password,
                    start_session, throttle, validate_new_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, conn=Depends(get_conn)):
    username = body.username.strip().lower()
    keys = (f"u:{username}", f"ip:{client_ip(request)}")
    if throttle.blocked(*keys):
        audit("login_blocked", request, username=username)
        raise HTTPException(429, f"Too many failed attempts. Try again in {config.LOGIN_LOCK_MINUTES} minutes.")
    acct = conn.execute(select(db.account).where(db.account.c.username == username)).mappings().first()
    ok = check_password(acct["password_hash"] if acct else None, body.password)
    if not ok or not acct["is_active"] or acct["auth_provider"] != "local":
        throttle.fail(*keys)
        audit("login_failed", request, username=username)
        raise HTTPException(401, "Invalid username or password.")
    throttle.reset(*keys)
    start_session(conn, acct["id"], request, response)
    audit("login", request, dict(acct))
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, conn=Depends(get_conn)):
    acct = None
    try:
        acct = current_account(request, conn)
    except HTTPException:
        pass
    end_session(conn, request, response)
    if acct:
        audit("logout", request, acct, detail={"reason": request.headers.get("x-logout-reason", "user")[:40]})
    return {"ok": True}


@router.get("/me")
def me(acct=Depends(current_account)):
    return {**acct, "idle_minutes": config.SESSION_IDLE_MINUTES}


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


@router.post("/password")
def change_password(body: PasswordChange, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    row = conn.execute(select(db.account.c.password_hash).where(db.account.c.id == acct["id"])).first()
    if not check_password(row[0], body.current_password):
        raise HTTPException(403, "Current password is incorrect.")
    validate_new_password(body.new_password)
    conn.execute(update(db.account).where(db.account.c.id == acct["id"]).values(password_hash=hash_password(body.new_password)))
    audit("password_changed", request, acct)
    return {"ok": True}
