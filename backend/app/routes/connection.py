"""Device connection and data sync through Open Wearables, per patient (same access rules as viewing)."""
import io
from datetime import timedelta
from uuid import UUID

import segno

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from .. import config, db
from ..auth import audit, current_account, get_conn, patient_if_allowed
from ..ow_client import OWError
from ..ow_sync import (OW_PROVIDER, check_connection, create_invite, enqueue, invite_view, job_view, latest_invite,
                       now)

router = APIRouter(prefix="/api/patients", tags=["connection"])


def _patient(conn, acct, patient_id, request):
    p = patient_if_allowed(conn, acct, patient_id)
    if not p:
        audit("patient_access_denied", request, acct, patient_id=patient_id)
        raise HTTPException(404, "Patient not found.")
    seed = conn.execute(select(db.ow_user.c.is_seed).where(db.ow_user.c.id == patient_id)).scalar()
    if seed:
        raise HTTPException(400, "Demo patients have synthetic data and no real device connection.")
    return p


def _ow_failed(e: OWError):
    # 502/503/504: the problem is on the Open Wearables side (or reaching it), not in this request.
    code = {"unreachable": 503, "not_configured": 503, "timeout": 504}.get(e.kind, 502)
    return HTTPException(code, {"message": e.message, "source": "open_wearables", "kind": e.kind})


def latest_job(conn, patient_id):
    return job_view(conn.execute(select(db.ow_sync_job).where(db.ow_sync_job.c.patient_id == patient_id)
                                 .order_by(db.ow_sync_job.c.id.desc())).mappings().first())


def connection_view(conn, p) -> dict:
    return {"connection_status": p["connection_status"], "message": p.get("connection_message"),
            "checked_at": p["connection_checked_at"].isoformat() if p.get("connection_checked_at") else None,
            "open_wearables_user_id": p.get("open_wearables_user_id"), "provider": p["device_provider"],
            "can_connect": p["device_provider"] in OW_PROVIDER, "latest_job": latest_job(conn, p["id"]),
            "invite": invite_view(latest_invite(conn, p["id"]))}


def _qr_svg(url: str) -> str:
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=4, border=2, xmldecl=False, svgns=True,
                                    title="QR code for the connection link")
    return buf.getvalue().decode()


@router.post("/{patient_id}/invite", status_code=201)
def invite(patient_id: UUID, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    """A link the patient opens on their own device to connect their own account. The clinician never
    signs in to the vendor. Earlier links for this patient stop working."""
    p = _patient(conn, acct, patient_id, request)
    if p["device_provider"] not in OW_PROVIDER:
        raise HTTPException(400, "File import has no device sign-in.")
    if p["connection_status"] == "connected":
        raise HTTPException(409, "The device is already connected.")
    base = config.PUBLIC_BASE_URL or str(request.base_url)
    try:
        link, inv = create_invite(conn, p, acct["id"], base)
    except OWError as e:
        audit("device_invite_failed", request, acct, patient_id=patient_id, group_id=p["group_id"], detail={"error": e.message})
        raise _ow_failed(e)
    audit("device_invite_created", request, acct, patient_id=patient_id, group_id=p["group_id"],
          detail={"provider": inv["provider"], "expires_at": inv["expires_at"].isoformat()})
    # The link itself is shown once, here; only a hash of its token is stored.
    return {"link": link, "qr_svg": _qr_svg(link), "invite": invite_view(inv), "connection_status": "pending",
            "local_only": any(h in link for h in ("://localhost", "://127.0.0.1"))}


@router.get("/{patient_id}/connection")
def connection(patient_id: UUID, request: Request, refresh: bool = True, acct=Depends(current_account), conn=Depends(get_conn)):
    """Current status, re-checked with Open Wearables (at most every 3 s)."""
    p = _patient(conn, acct, patient_id, request)
    recent = p.get("connection_checked_at") and now() - p["connection_checked_at"] < timedelta(seconds=3)
    if refresh and p.get("open_wearables_user_id") and p["device_provider"] in OW_PROVIDER and not recent:
        before = p["connection_status"]
        try:
            check_connection(conn, p)
        except OWError as e:
            raise _ow_failed(e)
        if before != p["connection_status"]:
            audit("device_connection_changed", request, acct, patient_id=patient_id, group_id=p["group_id"],
                  detail={"from": before, "to": p["connection_status"]})
        p = patient_if_allowed(conn, acct, patient_id)
    return connection_view(conn, p)


@router.post("/{patient_id}/sync", status_code=202)
def sync_now(patient_id: UUID, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _patient(conn, acct, patient_id, request)
    if p["connection_status"] != "connected":
        raise HTTPException(409, "Connect the device before syncing.")
    job = enqueue(conn, patient_id, "manual", acct["id"])
    audit("device_sync_requested", request, acct, patient_id=patient_id, group_id=p["group_id"], detail={"job_id": job["id"]})
    return job_view(job)


@router.get("/{patient_id}/sync")
def sync_status(patient_id: UUID, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    _patient(conn, acct, patient_id, request)
    return {"latest_job": latest_job(conn, patient_id)}
