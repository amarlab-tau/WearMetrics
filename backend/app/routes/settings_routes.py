from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .. import db
from ..auth import audit, current_account, get_conn, group_ids_for
from ..prefs import DEFAULTS, Settings, SettingsOverride, resolve

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings(acct=Depends(current_account), conn=Depends(get_conn)):
    own = conn.execute(select(db.clinician_settings.c.settings).where(db.clinician_settings.c.account_id == acct["id"])).scalar()
    gids = group_ids_for(conn, acct["id"])
    groups = []
    if gids:
        overrides = {r.group_id: r.settings for r in conn.execute(select(db.clinician_group_settings).where(
            db.clinician_group_settings.c.account_id == acct["id"]))}
        for g in conn.execute(select(db.program_group).where(db.program_group.c.id.in_(gids)).order_by(db.program_group.c.name)).mappings():
            groups.append({"id": g["id"], "name": g["name"], "override": overrides.get(g["id"])})
    return {"defaults": DEFAULTS.model_dump(), "mine": resolve(own, None).model_dump(), "has_own": own is not None,
            "groups": groups}


@router.put("")
def put_settings(body: Settings, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    data = body.model_dump()
    conn.execute(pg_insert(db.clinician_settings).values(account_id=acct["id"], settings=data)
                 .on_conflict_do_update(index_elements=["account_id"], set_={"settings": data, "updated_at": func.now()}))
    audit("settings_updated", request, acct)
    return {"ok": True}


@router.delete("")
def reset_settings(request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    conn.execute(delete(db.clinician_settings).where(db.clinician_settings.c.account_id == acct["id"]))
    audit("settings_reset", request, acct)
    return {"ok": True}


def _check_group(conn, acct, group_id):
    if group_id not in group_ids_for(conn, acct["id"]):
        raise HTTPException(404, "Group not found.")


@router.put("/groups/{group_id}")
def put_group_override(group_id: int, body: SettingsOverride, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    _check_group(conn, acct, group_id)
    data = body.model_dump(exclude_none=True)
    if not data:
        raise HTTPException(400, "Override at least one setting, or delete the override.")
    conn.execute(pg_insert(db.clinician_group_settings).values(account_id=acct["id"], group_id=group_id, settings=data)
                 .on_conflict_do_update(index_elements=["account_id", "group_id"], set_={"settings": data, "updated_at": func.now()}))
    audit("group_settings_updated", request, acct, group_id=group_id, detail={"fields": sorted(data)})
    return {"ok": True}


@router.delete("/groups/{group_id}")
def delete_group_override(group_id: int, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    _check_group(conn, acct, group_id)
    conn.execute(delete(db.clinician_group_settings).where(db.clinician_group_settings.c.account_id == acct["id"],
                                                           db.clinician_group_settings.c.group_id == group_id))
    audit("group_settings_deleted", request, acct, group_id=group_id)
    return {"ok": True}
