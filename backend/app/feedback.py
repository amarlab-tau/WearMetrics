"""Care team (contact list) and free-text clinician feedback per patient.

Care-team members are contacts only: they have no login and adding one grants no access to anything.
Feedback is written by the signed-in clinician, optionally on behalf of a care-team member. The author
may edit or delete their own note for EDIT_WINDOW after writing it; every edit keeps the previous text.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import insert, select, update

from . import db

PROFESSIONS = {
    "physician": "Physician",
    "nurse": "Nurse",
    "dietitian": "Dietitian",
    "nutritionist": "Nutritionist",
    "physical_therapist": "Physical therapist",
    "physiologist": "Physiologist",
    "psychologist": "Psychologist",
    "other": "Other",
}
EDIT_WINDOW = timedelta(hours=24)
MAX_BODY = 5000


def _clean(v):
    if isinstance(v, str):
        v = " ".join(v.split()) if "\n" not in v else v.strip()
    return v or None


class MemberIn(BaseModel):
    profession: str
    profession_other: Optional[str] = None
    name: str
    contact: Optional[str] = None

    @field_validator("profession")
    @classmethod
    def _prof(cls, v):
        if v not in PROFESSIONS:
            raise ValueError("Choose a profession from the list, or Other.")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        v = _clean(v)
        if not v:
            raise ValueError("Enter a name.")
        if len(v) > 120:
            raise ValueError("At most 120 characters.")
        return v

    @field_validator("profession_other", "contact")
    @classmethod
    def _opt(cls, v, info):
        v = _clean(v)
        limit = 80 if info.field_name == "profession_other" else 200
        if v and len(v) > limit:
            raise ValueError(f"At most {limit} characters.")
        return v

    @model_validator(mode="after")
    def _other(self):
        if self.profession == "other" and not self.profession_other:
            raise ValueError("profession_other: Name the profession.")
        if self.profession != "other":
            self.profession_other = None
        return self


class FeedbackIn(BaseModel):
    body: str
    member_id: Optional[int] = None
    noted_at: Optional[datetime] = None        # when the feedback was given; omitted = now (on create) / unchanged (on edit)

    @field_validator("body")
    @classmethod
    def _body(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("Write the feedback.")
        if len(v) > MAX_BODY:
            raise ValueError(f"At most {MAX_BODY} characters.")
        return v

    @field_validator("noted_at")
    @classmethod
    def _noted(cls, v):
        if v is None:
            return v
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        if v > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("The date and time cannot be in the future.")
        if v.year < 2000:
            raise ValueError("The date looks wrong.")
        return v


def profession_label(m) -> str:
    return m["profession_other"] if m["profession"] == "other" and m["profession_other"] else PROFESSIONS.get(m["profession"], m["profession"])


def member_view(m) -> dict:
    return {"id": m["id"], "profession": m["profession"], "profession_other": m["profession_other"],
            "profession_label": profession_label(m), "name": m["name"], "contact": m["contact"],
            "added_at": m["added_at"].isoformat(), "removed": m["removed_at"] is not None}


def members(conn, pid, include_removed=True):
    q = select(db.care_team_member).where(db.care_team_member.c.patient_id == pid)
    if not include_removed:
        q = q.where(db.care_team_member.c.removed_at.is_(None))
    return list(conn.execute(q.order_by(db.care_team_member.c.removed_at.is_not(None), db.care_team_member.c.profession,
                                        db.care_team_member.c.name)).mappings())


def get_member(conn, pid, mid, active=True):
    q = select(db.care_team_member).where(db.care_team_member.c.id == mid, db.care_team_member.c.patient_id == pid)
    if active:
        q = q.where(db.care_team_member.c.removed_at.is_(None))
    return conn.execute(q).mappings().first()


def add_member(conn, pid, body: MemberIn, acct_id) -> dict:
    mid = conn.execute(insert(db.care_team_member).values(patient_id=pid, added_by=acct_id, **body.model_dump())
                       .returning(db.care_team_member.c.id)).scalar()
    return get_member(conn, pid, mid)


def update_member(conn, pid, mid, body: MemberIn) -> Optional[dict]:
    if not get_member(conn, pid, mid):
        return None
    conn.execute(update(db.care_team_member).where(db.care_team_member.c.id == mid).values(**body.model_dump()))
    return get_member(conn, pid, mid)


def remove_member(conn, pid, mid, acct_id) -> bool:
    if not get_member(conn, pid, mid):
        return False
    conn.execute(update(db.care_team_member).where(db.care_team_member.c.id == mid)
                 .values(removed_at=datetime.now(timezone.utc), removed_by=acct_id))
    return True


def can_change(note, acct_id, now=None) -> bool:
    now = now or datetime.now(timezone.utc)
    return note["author_id"] == acct_id and note["deleted_at"] is None and now - note["created_at"] <= EDIT_WINDOW


def get_note(conn, pid, nid):
    return conn.execute(select(db.clinician_feedback).where(db.clinician_feedback.c.id == nid,
                                                            db.clinician_feedback.c.patient_id == pid)).mappings().first()


def add_note(conn, pid, body: FeedbackIn, acct_id) -> int:
    values = body.model_dump()
    values["noted_at"] = values["noted_at"] or datetime.now(timezone.utc)
    return conn.execute(insert(db.clinician_feedback).values(patient_id=pid, author_id=acct_id, **values)
                        .returning(db.clinician_feedback.c.id)).scalar()


def edit_note(conn, note, body: FeedbackIn, acct_id) -> bool:
    new = body.model_dump()
    if new["noted_at"] is None:
        new["noted_at"] = note["noted_at"]
    if all(note[k] == v for k, v in new.items()):
        return False
    conn.execute(insert(db.clinician_feedback_revision).values(
        feedback_id=note["id"], body=note["body"], member_id=note["member_id"], noted_at=note["noted_at"],
        replaced_by=acct_id))
    conn.execute(update(db.clinician_feedback).where(db.clinician_feedback.c.id == note["id"])
                 .values(**new, updated_at=datetime.now(timezone.utc)))
    return True


def delete_note(conn, note, acct_id):
    conn.execute(update(db.clinician_feedback).where(db.clinician_feedback.c.id == note["id"])
                 .values(deleted_at=datetime.now(timezone.utc), deleted_by=acct_id))


def view(conn, pid, acct_id) -> dict:
    team = members(conn, pid)
    by_id = {m["id"]: m for m in team}
    names = {a: (u, n) for a, u, n in conn.execute(select(db.account.c.id, db.account.c.username, db.account.c.display_name))}
    notes = list(conn.execute(select(db.clinician_feedback).where(db.clinician_feedback.c.patient_id == pid,
                                                                  db.clinician_feedback.c.deleted_at.is_(None))
                              .order_by(db.clinician_feedback.c.noted_at.desc(), db.clinician_feedback.c.id.desc())).mappings())
    revs = {}
    if notes:
        for r in conn.execute(select(db.clinician_feedback_revision)
                              .where(db.clinician_feedback_revision.c.feedback_id.in_([n["id"] for n in notes]))
                              .order_by(db.clinician_feedback_revision.c.id.desc())).mappings():
            revs.setdefault(r["feedback_id"], []).append({
                "body": r["body"], "replaced_at": r["replaced_at"].isoformat(),
                "replaced_by": (names.get(r["replaced_by"]) or (None, None))[1],
                "noted_at": r["noted_at"] and r["noted_at"].isoformat()})
    now = datetime.now(timezone.utc)

    def note_view(n):
        m = by_id.get(n["member_id"])
        u, dn = names.get(n["author_id"]) or (None, "deleted account")
        return {"id": n["id"], "body": n["body"], "author": dn, "author_username": u, "mine": n["author_id"] == acct_id,
                "member": member_view(m) if m else None,
                "noted_at": n["noted_at"].isoformat(),
                "created_at": n["created_at"].isoformat(), "updated_at": n["updated_at"] and n["updated_at"].isoformat(),
                "can_change": can_change(n, acct_id, now),
                "change_until": (n["created_at"] + EDIT_WINDOW).isoformat(), "revisions": revs.get(n["id"], [])}

    return {"professions": [{"key": k, "label": v} for k, v in PROFESSIONS.items()],
            "edit_window_hours": int(EDIT_WINDOW.total_seconds() // 3600),
            "care_team": [member_view(m) for m in team], "notes": [note_view(n) for n in notes]}
