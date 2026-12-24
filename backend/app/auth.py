"""Authentication, sessions, authorisation helpers and audit logging.

* Passwords: argon2id (argon2-cffi defaults), rehashed on login if parameters change.
* Sessions: random 256-bit token in an HttpOnly, SameSite=Strict cookie (Secure by default);
  only its SHA-256 is stored. Sliding inactivity timeout + absolute lifetime, enforced here.
* SSO-ready: `start_session()` is independent of how the user was authenticated. A future
  OIDC/SAML callback resolves (auth_provider, external_subject) -> account and calls it.
* Data access is always checked server-side against the clinician's group assignments.
"""
import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, insert, select, update

from . import config, db

_ph = PasswordHasher()
_DUMMY_HASH = _ph.hash(secrets.token_urlsafe(16))
MIN_PASSWORD_LEN = 12


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def check_password(stored: Optional[str], pw: str) -> bool:
    try:
        return _ph.verify(stored or _DUMMY_HASH, pw) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_new_password(pw: str) -> None:
    if len(pw) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters.")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


# ------------------------------------------------------------------ login throttling (in-process)
class _Throttle:
    def __init__(self):
        self._fails = {}
        self._lock = threading.Lock()

    def _prune(self, key):
        horizon = time.monotonic() - config.LOGIN_LOCK_MINUTES * 60
        self._fails[key] = [t for t in self._fails.get(key, []) if t > horizon]

    def blocked(self, *keys) -> bool:
        with self._lock:
            for k in keys:
                self._prune(k)
                if len(self._fails[k]) >= config.LOGIN_MAX_FAILURES:
                    return True
            return False

    def fail(self, *keys):
        with self._lock:
            for k in keys:
                self._fails.setdefault(k, []).append(time.monotonic())

    def reset(self, *keys):
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


throttle = _Throttle()


# ------------------------------------------------------------------ audit
def audit(action: str, request: Optional[Request] = None, account: Optional[dict] = None, *,
          username: Optional[str] = None, patient_id=None, group_id=None, detail=None) -> None:
    """Written in its own transaction so it persists even if the request then fails."""
    with db.engine.begin() as conn:
        conn.execute(insert(db.audit_log).values(
            account_id=account["id"] if account else None,
            username=(account or {}).get("username") or username,
            action=action, patient_id=patient_id, group_id=group_id, detail=detail,
            ip=client_ip(request) if request else None,
        ))


# ------------------------------------------------------------------ sessions
def start_session(conn, account_id: int, request: Request, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    now = _now()
    conn.execute(insert(db.session).values(
        token_hash=_token_hash(token), account_id=account_id, created_at=now, last_seen_at=now,
        expires_at=now + timedelta(hours=config.SESSION_MAX_HOURS), ip=client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:255],
    ))
    conn.execute(update(db.account).where(db.account.c.id == account_id).values(last_login_at=now))
    response.set_cookie(config.SESSION_COOKIE, token, httponly=True, secure=config.COOKIE_SECURE,
                        samesite="strict", path="/")


def end_session(conn, request: Request, response: Response) -> None:
    token = request.cookies.get(config.SESSION_COOKIE)
    if token:
        conn.execute(delete(db.session).where(db.session.c.token_hash == _token_hash(token)))
    response.delete_cookie(config.SESSION_COOKIE, path="/", secure=config.COOKIE_SECURE, httponly=True, samesite="strict")


def get_conn():
    with db.engine.begin() as conn:
        yield conn


def current_account(request: Request, conn=Depends(get_conn)) -> dict:
    token = request.cookies.get(config.SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Not signed in.")
    th = _token_hash(token)
    row = conn.execute(
        select(db.session, db.account.c.username, db.account.c.display_name, db.account.c.role,
               db.account.c.is_active, db.account.c.auth_provider)
        .join(db.account, db.account.c.id == db.session.c.account_id)
        .where(db.session.c.token_hash == th)
    ).mappings().first()
    now = _now()
    if not row:
        raise HTTPException(401, "Session not found.")
    idle_limit = row["last_seen_at"] + timedelta(minutes=config.SESSION_IDLE_MINUTES)
    if not row["is_active"] or now > row["expires_at"] or now > idle_limit:
        with db.engine.begin() as c2:
            c2.execute(delete(db.session).where(db.session.c.token_hash == th))
        reason = "inactive account" if not row["is_active"] else ("idle timeout" if now > idle_limit else "max lifetime")
        audit("session_expired", request, {"id": row["account_id"], "username": row["username"]}, detail={"reason": reason})
        raise HTTPException(401, "Session expired.")
    if (now - row["last_seen_at"]).total_seconds() > 20:
        conn.execute(update(db.session).where(db.session.c.token_hash == th).values(last_seen_at=now))
    return {"id": row["account_id"], "username": row["username"], "display_name": row["display_name"],
            "role": row["role"], "auth_provider": row["auth_provider"]}


def require_admin(acct: dict = Depends(current_account)) -> dict:
    if acct["role"] != "admin":
        raise HTTPException(403, "Administrator role required.")
    return acct


# ------------------------------------------------------------------ authorisation
def group_ids_for(conn, account_id: int) -> set:
    return {r[0] for r in conn.execute(select(db.account_group.c.group_id).where(db.account_group.c.account_id == account_id))}


def patient_if_allowed(conn, account: dict, patient_id) -> Optional[dict]:
    """The patient row if (and only if) it is in one of the account's groups. Role grants nothing extra."""
    row = conn.execute(
        select(db.patient, db.program_group.c.name.label("group_name"))
        .join(db.program_group, db.program_group.c.id == db.patient.c.group_id)
        .join(db.account_group, db.account_group.c.group_id == db.patient.c.group_id)
        .where(db.patient.c.id == patient_id, db.account_group.c.account_id == account["id"])
    ).mappings().first()
    return dict(row) if row else None
