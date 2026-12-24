"""Medical summary: validation, derived values, change history; and the Day/Week/Month periods.

Pseudonymous by design: birth year (not date), no names, ID numbers, addresses or phone numbers.
The program join date is app.patient.enrolled_on.
"""
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import insert, select

from . import db

SEXES = ("female", "male", "other", "unknown")
FIELDS = ("birth_year", "sex", "height_cm", "surgery_type", "surgery_date", "clinical_notes", "program_join_date")

# Sensible ranges: wide enough for any adult patient, narrow enough to catch typos (e.g. 1.75 m entered as 175 kg).
HEIGHT_CM = (100, 230)
WEIGHT_KG = (25, 350)
NOTES_MAX = 1000


def _blank(v):
    return None if isinstance(v, str) and not v.strip() else (v.strip() if isinstance(v, str) else v)


def _date_bounds(today: date):
    return date(2000, 1, 1), today + timedelta(days=1)


class MedicalIn(BaseModel):
    """Every field optional; a field that is present (even null) is changed."""
    model_config = ConfigDict(extra="forbid")
    birth_year: Optional[int] = None
    sex: Optional[Literal["female", "male", "other", "unknown"]] = None
    height_cm: Optional[float] = None
    surgery_type: Optional[str] = Field(default=None, max_length=120)
    surgery_date: Optional[date] = None
    clinical_notes: Optional[str] = Field(default=None, max_length=NOTES_MAX)
    program_join_date: Optional[date] = None

    @field_validator("surgery_type", "clinical_notes", mode="before")
    @classmethod
    def _txt(cls, v):
        return _blank(v)

    @field_validator("sex", mode="before")
    @classmethod
    def _sex(cls, v):
        v = _blank(v)
        if v is not None and v not in SEXES:
            raise ValueError("Choose female, male, other or unknown.")
        return v

    @field_validator("birth_year")
    @classmethod
    def _by(cls, v):
        this = date.today().year
        if v is not None and not (this - 120 <= v <= this - 1):
            raise ValueError(f"Birth year must be between {this - 120} and {this - 1}.")
        return v

    @field_validator("height_cm")
    @classmethod
    def _h(cls, v):
        if v is not None and not (HEIGHT_CM[0] <= v <= HEIGHT_CM[1]):
            raise ValueError(f"Height must be {HEIGHT_CM[0]}–{HEIGHT_CM[1]} cm.")
        return None if v is None else round(v, 1)

    @field_validator("surgery_date")
    @classmethod
    def _sd(cls, v):
        today = date.today()
        if v is not None and not (today - timedelta(days=365 * 20) <= v <= today + timedelta(days=365 * 3)):
            raise ValueError("Surgery date must be within the last 20 years or the next 3 years.")
        return v

    @field_validator("program_join_date")
    @classmethod
    def _pj(cls, v):
        lo, hi = _date_bounds(date.today())
        if v is not None and not (lo <= v <= hi):
            raise ValueError("Program join date must be between 2000 and today.")
        return v


class WeightIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weight_kg: float
    measured_on: Optional[date] = None

    @field_validator("weight_kg")
    @classmethod
    def _w(cls, v):
        if not (WEIGHT_KG[0] <= v <= WEIGHT_KG[1]):
            raise ValueError(f"Weight must be {WEIGHT_KG[0]}–{WEIGHT_KG[1]} kg.")
        return round(v, 1)

    @field_validator("measured_on")
    @classmethod
    def _m(cls, v):
        lo, hi = _date_bounds(date.today())
        if v is not None and not (lo <= v <= hi):
            raise ValueError("Measurement date must be between 2000 and today.")
        return v


# --------------------------------------------------------------------------------- derived values
def age_from_year(birth_year: Optional[int], today: date) -> Optional[int]:
    """Age from the birth year alone: the age reached this calendar year (may be 1 more than today's)."""
    return None if birth_year is None else today.year - birth_year


def bmi(weight_kg, height_cm) -> Optional[float]:
    if weight_kg is None or not height_cm:
        return None
    m = float(height_cm) / 100
    return round(float(weight_kg) / (m * m), 1)


def surgery_days(surgery_date: Optional[date], today: date) -> dict:
    """{'days_to_surgery': n} before (0 on the day), {'days_since_surgery': n} after."""
    if surgery_date is None:
        return {"days_to_surgery": None, "days_since_surgery": None}
    d = (surgery_date - today).days
    return {"days_to_surgery": d if d >= 0 else None, "days_since_surgery": -d if d < 0 else None}


def days_in_program(join: Optional[date], today: date) -> Optional[int]:
    """Days since joining: 0 on the join day; None if the join date is in the future."""
    if join is None:
        return None
    d = (today - join).days
    return d if d >= 0 else None


def latest_weight(conn, pid) -> Optional[dict]:
    r = conn.execute(select(db.patient_weight.c.weight_kg, db.patient_weight.c.measured_on)
                     .where(db.patient_weight.c.patient_id == pid)
                     .order_by(db.patient_weight.c.measured_on.desc(), db.patient_weight.c.id.desc())).first()
    return None if not r else {"weight_kg": float(r[0]), "measured_on": r[1].isoformat()}


def summary(p: dict, weight: Optional[dict], today: date) -> dict:
    """The medical summary card: stored fields plus values derived for `today`."""
    w = weight["weight_kg"] if weight else None
    return {
        "birth_year": p.get("birth_year"), "age": age_from_year(p.get("birth_year"), today), "sex": p.get("sex"),
        "height_cm": None if p.get("height_cm") is None else float(p["height_cm"]),
        "weight_kg": w, "weight_measured_on": weight["measured_on"] if weight else None, "bmi": bmi(w, p.get("height_cm")),
        "surgery_type": p.get("surgery_type"), "surgery_date": p["surgery_date"].isoformat() if p.get("surgery_date") else None,
        **surgery_days(p.get("surgery_date"), today),
        "program_join_date": p["enrolled_on"].isoformat() if p.get("enrolled_on") else None,
        "days_in_program": days_in_program(p.get("enrolled_on"), today),
        "clinical_notes": p.get("clinical_notes"), "as_of": today.isoformat(),
    }


# ----------------------------------------------------------------------------------- change history
def _s(v):
    if v is None:
        return None
    if isinstance(v, (date,)):
        return v.isoformat()
    if isinstance(v, (float, Decimal)):
        return f"{float(v):g}"
    return str(v)


def apply_changes(conn, p: dict, changes: dict, account_id: Optional[int]) -> list:
    """Write the fields that really changed and log each one. Returns the changed field names."""
    column = {"program_join_date": "enrolled_on"}
    values, changed = {}, []
    for f, new in changes.items():
        col = column.get(f, f)
        if f == "program_join_date" and new is None:
            continue  # required: cannot be cleared
        old = p.get(col)
        if _s(old) == _s(new):
            continue
        values[col] = new
        changed.append(f)
        conn.execute(insert(db.patient_change).values(patient_id=p["id"], account_id=account_id, field=f,
                                                      old_value=_s(old), new_value=_s(new)))
    if values:
        conn.execute(db.patient.update().where(db.patient.c.id == p["id"]).values(**values))
    return changed


def add_weight(conn, pid, w: WeightIn, account_id: Optional[int], today: date) -> dict:
    measured = w.measured_on or today
    conn.execute(insert(db.patient_weight).values(patient_id=pid, weight_kg=w.weight_kg, measured_on=measured,
                                                  recorded_by=account_id))
    conn.execute(insert(db.patient_change).values(patient_id=pid, account_id=account_id, field="weight_kg",
                                                  old_value=None, new_value=f"{w.weight_kg:g} kg on {measured.isoformat()}"))
    return {"weight_kg": w.weight_kg, "measured_on": measured.isoformat()}


# --------------------------------------------------------------------------------------- periods
SCOPE_DAYS = {"day": 1, "week": 7, "month": 30}


def period(scope: str, end: date) -> dict:
    """Rolling period ending on `end` (inclusive): day = 1 day, week = 7 days, month = 30 days.
    prev/next move by the period length."""
    n = SCOPE_DAYS[scope]
    start = end - timedelta(days=n - 1)
    return {"scope": scope, "start": start.isoformat(), "end": end.isoformat(), "days": n,
            "prev_end": (end - timedelta(days=n)).isoformat(), "next_end": (end + timedelta(days=n)).isoformat()}


class PeriodModel(BaseModel):
    scope: Literal["day", "week", "month"] = "week"
    end: Optional[date] = None

    @model_validator(mode="after")
    def _ok(self):
        if self.end is not None and self.end.year < 2000:
            raise ValueError("Period end looks wrong.")
        return self
