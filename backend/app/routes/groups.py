"""Clinician-created groups and patients.

Scoping: a clinician sees and adds to only the groups they belong to (app.account_group). Creating a
group makes its creator a member. A new patient is a local Open Wearables-shaped user (ow.user row,
same id) with no connection and no data until a device is connected through Open Wearables.
"""
import re
import uuid
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError

from .. import db
from ..auth import audit, current_account, get_conn, group_ids_for
from ..catalog import PATIENT_PROVIDER_LABELS
from ..medical import FIELDS as MEDICAL_FIELDS, WEIGHT_KG, MedicalIn, WeightIn, add_weight, apply_changes
from ..ow_client import OWError
from ..ow_sync import OW_PROVIDER, ensure_ow_user

router = APIRouter(prefix="/api", tags=["groups"])

STUDY_CODE_RULE = "Use 1–40 letters, digits, '.', '_' or '-', starting with a letter or digit (a pseudonymous code, not a name)."


def require_clinician(acct: dict = Depends(current_account)) -> dict:
    if acct["role"] != "clinician":
        raise HTTPException(403, "Only clinician accounts can create groups and patients.")
    return acct


def _blank_to_none(v):
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


class GroupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: Optional[str] = None

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        v = _blank_to_none(v)
        if v is None:
            raise ValueError("Enter a group name.")
        if not isinstance(v, str) or len(v) > 120:
            raise ValueError("Group name must be at most 120 characters.")
        return " ".join(v.split())

    @field_validator("description", mode="before")
    @classmethod
    def _desc(cls, v):
        v = _blank_to_none(v)
        if v is not None and (not isinstance(v, str) or len(v) > 500):
            raise ValueError("Description must be at most 500 characters.")
        return v


class PatientIn(MedicalIn):
    # extra="forbid": the record is pseudonymous; a client cannot slip in names, IDs or contact details.
    # Medical fields (birth year, sex, height, surgery, notes) are inherited from MedicalIn, all optional.
    model_config = ConfigDict(extra="forbid")
    study_code: str
    group_id: int
    device_provider: str
    enrolled_on: Optional[date] = None          # program join date (older clients); program_join_date also accepted
    weight_kg: Optional[float] = None
    weight_measured_on: Optional[date] = None

    @field_validator("weight_kg")
    @classmethod
    def _wkg(cls, v):
        if v is not None and not (WEIGHT_KG[0] <= v <= WEIGHT_KG[1]):
            raise ValueError(f"Weight must be {WEIGHT_KG[0]}–{WEIGHT_KG[1]} kg.")
        return None if v is None else round(v, 1)

    @field_validator("weight_measured_on")
    @classmethod
    def _wdate(cls, v):
        if v is not None and not (date(2000, 1, 1) <= v <= date.today() + timedelta(days=1)):
            raise ValueError("Measurement date must be between 2000 and today.")
        return v

    @field_validator("study_code", mode="before")
    @classmethod
    def _code(cls, v):
        v = _blank_to_none(v)
        if v is None:
            raise ValueError("Enter a study code.")
        if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}", v):
            raise ValueError(STUDY_CODE_RULE)
        return v

    @field_validator("group_id", mode="before")
    @classmethod
    def _group(cls, v):
        if v in (None, ""):
            raise ValueError("Choose a group.")
        return v

    @field_validator("device_provider", mode="before")
    @classmethod
    def _provider(cls, v):
        if v not in db.PATIENT_PROVIDERS:
            raise ValueError("Choose a device provider: " + ", ".join(PATIENT_PROVIDER_LABELS[p] for p in db.PATIENT_PROVIDERS) + ".")
        return v

    @field_validator("enrolled_on")
    @classmethod
    def _enrolled(cls, v):
        if v is not None and v > date.today() + timedelta(days=1):  # 1 day of slack for clinicians east of the server's UTC
            raise ValueError("Enrolment date cannot be in the future.")
        if v is not None and v.year < 2000:
            raise ValueError("Enrolment date looks wrong.")
        return v


def _group_rows(conn, gids):
    if not gids:
        return []
    counts = dict(conn.execute(select(db.patient.c.group_id, func.count())
                               .where(db.patient.c.group_id.in_(gids)).group_by(db.patient.c.group_id)).all())
    return [{"id": g["id"], "name": g["name"], "description": g["description"],
             "created_at": g["created_at"].isoformat() if g["created_at"] else None,
             "patient_count": counts.get(g["id"], 0)}
            for g in conn.execute(select(db.program_group).where(db.program_group.c.id.in_(gids))
                                  .order_by(db.program_group.c.name)).mappings()]


@router.get("/groups")
def list_groups(acct=Depends(current_account), conn=Depends(get_conn)):
    """Only the groups the caller belongs to."""
    return _group_rows(conn, group_ids_for(conn, acct["id"]))


@router.post("/groups", status_code=201)
def create_group(body: GroupIn, request: Request, acct=Depends(require_clinician), conn=Depends(get_conn)):
    # Serialise group creation per clinician so two concurrent requests cannot both pass the name check.
    conn.execute(text("SELECT pg_advisory_xact_lock(727100, :a)"), {"a": acct["id"]})
    clash = conn.execute(
        select(db.program_group.c.id)
        .join(db.account_group, db.account_group.c.group_id == db.program_group.c.id)
        .where(db.account_group.c.account_id == acct["id"], func.lower(db.program_group.c.name) == body.name.lower())
    ).first()
    if clash:
        raise HTTPException(409, {"message": f"You already have a group called “{body.name}”.",
                                  "errors": {"name": "You already have a group with this name."}})
    gid = conn.execute(insert(db.program_group).values(
        name=body.name, description=body.description, created_by_clinician_id=acct["id"]).returning(db.program_group.c.id)).scalar()
    conn.execute(insert(db.account_group).values(account_id=acct["id"], group_id=gid))
    audit("group_created", request, acct, group_id=gid, detail={"name": body.name})
    row = conn.execute(select(db.program_group).where(db.program_group.c.id == gid)).mappings().one()
    return {"id": gid, "name": row["name"], "description": row["description"],
            "created_at": row["created_at"].isoformat(), "patient_count": 0}


@router.post("/patients", status_code=201)
def create_patient(body: PatientIn, request: Request, acct=Depends(require_clinician), conn=Depends(get_conn)):
    # 403 whether the group does not exist or belongs to others: do not reveal which.
    if body.group_id not in group_ids_for(conn, acct["id"]):
        audit("patient_create_denied", request, acct, group_id=body.group_id)
        raise HTTPException(403, {"message": "You can only add patients to groups you belong to.",
                                  "errors": {"group_id": "You are not a member of this group."}})
    conn.execute(text("SELECT pg_advisory_xact_lock(727101, :g)"), {"g": body.group_id})
    dup = conn.execute(select(db.patient.c.id).where(
        db.patient.c.group_id == body.group_id, func.lower(db.patient.c.label) == body.study_code.lower())).first()
    if dup:
        raise HTTPException(409, {"message": f"Study code {body.study_code} is already used in this group.",
                                  "errors": {"study_code": "Already used in this group."}})
    pid = uuid.uuid4()
    joined = body.program_join_date or body.enrolled_on or date.today()
    try:
        # The local Open Wearables-shaped user the data will be stored under once connected.
        conn.execute(insert(db.ow_user).values(id=pid, is_seed=False))
        conn.execute(insert(db.patient).values(
            id=pid, label=body.study_code, group_id=body.group_id, enrolled_on=joined,
            device_provider=body.device_provider, connection_status="not_connected", open_wearables_user_id=None,
            created_by_clinician_id=acct["id"]))
    except IntegrityError:
        raise HTTPException(409, {"message": f"Study code {body.study_code} is already used in this group.",
                                  "errors": {"study_code": "Already used in this group."}})
    # Medical details given in the form: stored and logged like later edits.
    medical = {f: getattr(body, f) for f in MEDICAL_FIELDS if f != "program_join_date" and getattr(body, f) is not None}
    if medical:
        apply_changes(conn, {"id": pid}, medical, acct["id"])
    if body.weight_kg is not None:
        add_weight(conn, pid, WeightIn(weight_kg=body.weight_kg, measured_on=body.weight_measured_on), acct["id"], date.today())
    # Matching Open Wearables user. If OW is down the patient is still saved; "Connect device" retries.
    ow_user_id, warning = None, None
    if body.device_provider in OW_PROVIDER:
        try:
            ow_user_id = ensure_ow_user(conn, {"id": pid, "open_wearables_user_id": None})
        except OWError as e:
            warning = f"Saved, but the Open Wearables user could not be created yet: {e.message} It will be retried on Connect device."
    audit("patient_created", request, acct, patient_id=pid, group_id=body.group_id,
          detail={"study_code": body.study_code, "device_provider": body.device_provider,
                  "open_wearables_user_id": ow_user_id})
    return {"id": str(pid), "study_code": body.study_code, "group_id": body.group_id,
            "device_provider": body.device_provider, "connection_status": "not_connected",
            "open_wearables_user_id": ow_user_id, "warning": warning,
            "enrolled_on": joined.isoformat(), "program_join_date": joined.isoformat()}
