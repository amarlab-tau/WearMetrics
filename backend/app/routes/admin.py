"""Administration: accounts, group assignments, groups, audit log. Admin role does NOT grant patient data access;
an admin sees patient data only for groups assigned to their own account."""
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select, update

from .. import db
from ..auth import audit, get_conn, hash_password, require_admin, validate_new_password

router = APIRouter(prefix="/api/admin", tags=["admin"])


class AccountIn(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=120)
    role: Literal["clinician", "admin"] = "clinician"
    password: str = Field(max_length=256)
    group_ids: List[int] = []


class AccountPatch(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    role: Optional[Literal["clinician", "admin"]] = None
    is_active: Optional[bool] = None
    password: Optional[str] = Field(default=None, max_length=256)
    group_ids: Optional[List[int]] = None


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=500)


def _valid_groups(conn, ids):
    if not ids:
        return []
    found = {r[0] for r in conn.execute(select(db.program_group.c.id).where(db.program_group.c.id.in_(ids)))}
    if found != set(ids):
        raise HTTPException(400, "Unknown group id.")
    return sorted(found)


@router.get("/accounts")
def list_accounts(admin=Depends(require_admin), conn=Depends(get_conn)):
    groups = {}
    for a, g in conn.execute(select(db.account_group.c.account_id, db.account_group.c.group_id)):
        groups.setdefault(a, []).append(g)
    rows = conn.execute(select(db.account.c.id, db.account.c.username, db.account.c.display_name, db.account.c.role,
                               db.account.c.is_active, db.account.c.auth_provider, db.account.c.created_at,
                               db.account.c.last_login_at).order_by(db.account.c.username)).mappings()
    return [{**dict(r), "group_ids": sorted(groups.get(r["id"], []))} for r in rows]


@router.post("/accounts", status_code=201)
def create_account(body: AccountIn, request: Request, admin=Depends(require_admin), conn=Depends(get_conn)):
    validate_new_password(body.password)
    uname = body.username.lower()
    if conn.execute(select(db.account.c.id).where(db.account.c.username == uname)).first():
        raise HTTPException(409, "Username already exists.")
    gids = _valid_groups(conn, body.group_ids)
    aid = conn.execute(insert(db.account).values(username=uname, display_name=body.display_name, role=body.role,
                                                 password_hash=hash_password(body.password)).returning(db.account.c.id)).scalar()
    if gids:
        conn.execute(insert(db.account_group), [{"account_id": aid, "group_id": g} for g in gids])
    audit("admin_account_created", request, admin, detail={"account_id": aid, "username": uname, "role": body.role, "group_ids": gids})
    return {"id": aid}


@router.patch("/accounts/{account_id}")
def patch_account(account_id: int, body: AccountPatch, request: Request, admin=Depends(require_admin), conn=Depends(get_conn)):
    row = conn.execute(select(db.account).where(db.account.c.id == account_id)).mappings().first()
    if not row:
        raise HTTPException(404, "Account not found.")
    if account_id == admin["id"] and (body.is_active is False or body.role == "clinician"):
        raise HTTPException(400, "You cannot deactivate or demote your own account.")
    values, changed = {}, []
    for f in ("display_name", "role", "is_active"):
        v = getattr(body, f)
        if v is not None:
            values[f] = v
            changed.append(f)
    if body.password is not None:
        validate_new_password(body.password)
        values["password_hash"] = hash_password(body.password)
        changed.append("password")
    if values:
        conn.execute(update(db.account).where(db.account.c.id == account_id).values(**values))
    if body.group_ids is not None:
        gids = _valid_groups(conn, body.group_ids)
        conn.execute(delete(db.account_group).where(db.account_group.c.account_id == account_id))
        if gids:
            conn.execute(insert(db.account_group), [{"account_id": account_id, "group_id": g} for g in gids])
        changed.append("groups")
    if body.is_active is False or body.password is not None or body.role is not None:
        conn.execute(delete(db.session).where(db.session.c.account_id == account_id))  # force re-login
    audit("admin_account_updated", request, admin, detail={"account_id": account_id, "username": row["username"],
                                                           "changed": changed, "group_ids": body.group_ids})
    return {"ok": True}


@router.get("/groups")
def list_groups(admin=Depends(require_admin), conn=Depends(get_conn)):
    counts = dict(conn.execute(select(db.patient.c.group_id, func.count()).group_by(db.patient.c.group_id)).all())
    return [{**dict(g), "patient_count": counts.get(g["id"], 0)}
            for g in conn.execute(select(db.program_group).order_by(db.program_group.c.name)).mappings()]


@router.post("/groups", status_code=201)
def create_group(body: GroupIn, request: Request, admin=Depends(require_admin), conn=Depends(get_conn)):
    if conn.execute(select(db.program_group.c.id).where(db.program_group.c.name == body.name)).first():
        raise HTTPException(409, "A group with that name exists.")
    gid = conn.execute(insert(db.program_group).values(name=body.name, description=body.description).returning(db.program_group.c.id)).scalar()
    audit("admin_group_created", request, admin, group_id=gid, detail={"name": body.name})
    return {"id": gid}


@router.get("/audit")
def audit_log(admin=Depends(require_admin), conn=Depends(get_conn),
              action: Optional[str] = None, username: Optional[str] = None, patient_id: Optional[UUID] = None,
              limit: int = Query(200, ge=1, le=1000)):
    q = (select(db.audit_log, db.patient.c.label.label("patient_label"))
         .outerjoin(db.patient, db.patient.c.id == db.audit_log.c.patient_id)
         .order_by(db.audit_log.c.id.desc()).limit(limit))
    if action:
        q = q.where(db.audit_log.c.action == action)
    if username:
        q = q.where(db.audit_log.c.username == username.lower())
    if patient_id:
        q = q.where(db.audit_log.c.patient_id == patient_id)
    return [dict(r) for r in conn.execute(q).mappings()]
