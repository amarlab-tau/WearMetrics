"""Medical summary per patient: read, edit (every change logged), weight history."""
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from .. import db
from ..auth import audit, current_account, get_conn, patient_if_allowed
from ..medical import MedicalIn, WeightIn, add_weight, apply_changes, latest_weight, summary

router = APIRouter(prefix="/api/patients", tags=["medical"])


def patient_today(conn, pid):
    """The patient's own calendar day (local time for real patients, UTC for demo patients)."""
    from ..ow_sync import local_date, patient_offset
    return local_date(datetime.now(timezone.utc), patient_offset(conn, pid))


def _allowed(conn, acct, pid, request):
    p = patient_if_allowed(conn, acct, pid)
    if not p:
        audit("patient_access_denied", request, acct, patient_id=pid)
        raise HTTPException(404, "Patient not found.")
    return p


def medical_view(conn, p) -> dict:
    today = patient_today(conn, p["id"])
    weights = [{"weight_kg": float(w), "measured_on": d.isoformat()} for w, d in conn.execute(
        select(db.patient_weight.c.weight_kg, db.patient_weight.c.measured_on).where(db.patient_weight.c.patient_id == p["id"])
        .order_by(db.patient_weight.c.measured_on.desc(), db.patient_weight.c.id.desc()))]
    changes = [{"at": r["changed_at"].isoformat(), "by": r["username"], "field": r["field"], "old": r["old_value"], "new": r["new_value"]}
               for r in conn.execute(select(db.patient_change, db.account.c.username)
                                     .outerjoin(db.account, db.account.c.id == db.patient_change.c.account_id)
                                     .where(db.patient_change.c.patient_id == p["id"])
                                     .order_by(db.patient_change.c.id.desc()).limit(100)).mappings()]
    return {"summary": summary(p, weights[0] if weights else None, today), "weights": weights, "changes": changes}


@router.get("/{patient_id}/medical")
def get_medical(patient_id: UUID, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    audit("view_patient_medical", request, acct, patient_id=patient_id, group_id=p["group_id"])
    return medical_view(conn, p)


@router.put("/{patient_id}/medical")
def put_medical(patient_id: UUID, body: MedicalIn, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    changed = apply_changes(conn, p, {f: getattr(body, f) for f in body.model_fields_set}, acct["id"])
    if changed:
        audit("patient_medical_updated", request, acct, patient_id=patient_id, group_id=p["group_id"], detail={"fields": changed})
    return {**medical_view(conn, patient_if_allowed(conn, acct, patient_id)), "changed": changed}


@router.post("/{patient_id}/weights", status_code=201)
def post_weight(patient_id: UUID, body: WeightIn, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    w = add_weight(conn, patient_id, body, acct["id"], patient_today(conn, patient_id))
    audit("patient_weight_added", request, acct, patient_id=patient_id, group_id=p["group_id"], detail=w)
    return medical_view(conn, p)


__all__ = ["router", "medical_view", "patient_today", "latest_weight"]
