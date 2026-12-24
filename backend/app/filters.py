"""Group overview filters, applied on the server.

Different filters combine with AND. Several values inside one filter (e.g. sex=female,other or
flag=hrv_drop,rhr_rise) combine with OR. A range filter excludes patients with no value for it
(an unknown age is not "between 40 and 60").
"""
from typing import List, Literal, Optional

from fastapi import Query
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

from .medical import SEXES

STATUSES = ("not_connected", "pending", "connected", "error")
PROVIDERS = ("whoop", "polar", "garmin", "oura", "file_import")
RANGES = {  # filter name -> key in a row's "attrs"
    "dts": "days_to_surgery", "dss": "days_since_surgery", "dip": "days_in_program",
    "age": "age", "weight": "weight_kg", "bmi": "bmi",
}


def _csv(v):
    if v is None or v == "":
        return []
    return [x.strip() for x in (v.split(",") if isinstance(v, str) else v) if x and x.strip()]


class OverviewFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flag: List[str] = []                      # ["any"] or rule ids
    sex: List[str] = []
    provider: List[str] = []
    status: List[str] = []
    dts_min: Optional[int] = None
    dts_max: Optional[int] = None
    dss_min: Optional[int] = None
    dss_max: Optional[int] = None
    dip_min: Optional[int] = None
    dip_max: Optional[int] = None
    age_min: Optional[int] = None
    age_max: Optional[int] = None
    weight_min: Optional[float] = None
    weight_max: Optional[float] = None
    bmi_min: Optional[float] = None
    bmi_max: Optional[float] = None
    wear_below: Optional[float] = None        # percent
    wear_days: Literal[7, 30] = 7

    @field_validator("flag", "sex", "provider", "status", mode="before")
    @classmethod
    def _lists(cls, v):
        return _csv(v)

    @field_validator("sex")
    @classmethod
    def _sex(cls, v):
        bad = [x for x in v if x not in SEXES]
        if bad:
            raise ValueError(f"Unknown sex {bad[0]!r}; use {', '.join(SEXES)}.")
        return v

    @field_validator("provider")
    @classmethod
    def _prov(cls, v):
        bad = [x for x in v if x not in PROVIDERS]
        if bad:
            raise ValueError(f"Unknown device provider {bad[0]!r}.")
        return v

    @field_validator("status")
    @classmethod
    def _status(cls, v):
        bad = [x for x in v if x not in STATUSES]
        if bad:
            raise ValueError(f"Unknown connection status {bad[0]!r}.")
        return v

    @field_validator("wear_below")
    @classmethod
    def _wear(cls, v):
        if v is not None and not (0 < v <= 100):
            raise ValueError("Wear threshold must be between 0 and 100 %.")
        return v

    @model_validator(mode="after")
    def _ranges(self):
        for name in RANGES:
            lo, hi = getattr(self, f"{name}_min"), getattr(self, f"{name}_max")
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"{name}: minimum is larger than maximum.")
        return self

    @property
    def active(self) -> bool:
        return any([self.flag, self.sex, self.provider, self.status, self.wear_below is not None,
                    *[getattr(self, f"{n}_{e}") is not None for n in RANGES for e in ("min", "max")]])


def parse(flag: Optional[str] = Query(None), sex: Optional[str] = Query(None), provider: Optional[str] = Query(None),
          status: Optional[str] = Query(None),
          dts_min: Optional[str] = None, dts_max: Optional[str] = None, dss_min: Optional[str] = None,
          dss_max: Optional[str] = None, dip_min: Optional[str] = None, dip_max: Optional[str] = None,
          age_min: Optional[str] = None, age_max: Optional[str] = None, weight_min: Optional[str] = None,
          weight_max: Optional[str] = None, bmi_min: Optional[str] = None, bmi_max: Optional[str] = None,
          wear_below: Optional[str] = None, wear_days: Optional[str] = None) -> OverviewFilter:
    """FastAPI dependency: query string -> OverviewFilter; invalid values become a 400."""
    raw = {k: v for k, v in locals().items() if v not in (None, "")}
    if "wear_days" in raw and str(raw["wear_days"]).isdigit():
        raw["wear_days"] = int(raw["wear_days"])   # query strings are text; the Literal needs 7 or 30
    try:
        return OverviewFilter(**raw)
    except ValidationError as e:
        raise RequestValidationError([{**err, "loc": ("query", *err.get("loc", ()))} for err in e.errors()])


def matches(row: dict, f: OverviewFilter) -> bool:
    """row = {"flags": [rule ids active], "attrs": {...}, "device_provider", "connection_status", "wear_pct"}."""
    a = row.get("attrs") or {}
    if f.flag:
        active = set(row.get("flags") or [])
        if "any" in f.flag:
            if not active:
                return False
        elif not active.intersection(f.flag):
            return False
    if f.sex and a.get("sex") not in f.sex:
        return False
    if f.provider and row.get("device_provider") not in f.provider:
        return False
    if f.status and row.get("connection_status") not in f.status:
        return False
    for name, key in RANGES.items():
        lo, hi = getattr(f, f"{name}_min"), getattr(f, f"{name}_max")
        if lo is None and hi is None:
            continue
        v = a.get(key)
        if v is None or (lo is not None and v < lo) or (hi is not None and v > hi):
            return False
    if f.wear_below is not None:
        w = row.get("wear_pct")
        if w is None or w >= f.wear_below:
            return False
    return True


def wear_pct(days: list, n: int) -> Optional[float]:
    """Mean wear coverage over the last n days, in %; a day with no data counts as 0 % worn."""
    last = days[-n:]
    if not last:
        return None
    return round(100 * sum((d.get("wear_coverage") or 0.0) for d in last) / n, 1)
