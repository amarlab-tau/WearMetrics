"""Per-clinician customisation: schema, validation, defaults and resolution.

Resolution order (per field): system defaults <- clinician settings <- clinician's per-group override.
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from .catalog import METRIC_BY_KEY, METRICS

RuleKind = Literal["baseline", "threshold", "outside_band", "missing", "low_wear"]


class FlagRule(BaseModel):
    id: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    enabled: bool = True
    kind: RuleKind
    metric: Optional[str] = None
    direction: Optional[Literal["above", "below", "either"]] = None
    amount: Optional[float] = None
    unit: Optional[Literal["pct", "abs"]] = None  # baseline rules: % of baseline median or absolute units
    consecutive: int = Field(default=1, ge=1, le=14)
    min_days: Optional[int] = Field(default=None, ge=1, le=30)  # missing / low_wear
    window_days: Optional[int] = Field(default=None, ge=1, le=30)

    @model_validator(mode="after")
    def _check(self):
        if self.kind in ("baseline", "threshold", "outside_band"):
            if not self.metric or self.metric not in METRIC_BY_KEY or METRIC_BY_KEY[self.metric]["kind"] != "line":
                raise ValueError(f"rule {self.id}: unknown or non-numeric metric {self.metric!r}")
            if self.direction is None:
                raise ValueError(f"rule {self.id}: direction required")
            if self.kind != "outside_band":
                if self.direction == "either":
                    raise ValueError(f"rule {self.id}: direction must be above or below")
                if self.amount is None:
                    raise ValueError(f"rule {self.id}: amount required")
            if self.kind == "baseline":
                if self.unit is None:
                    raise ValueError(f"rule {self.id}: unit required (pct or abs)")
                if self.amount is None or self.amount <= 0:
                    raise ValueError(f"rule {self.id}: amount must be positive")
        else:
            if not self.min_days or not self.window_days or self.min_days > self.window_days:
                raise ValueError(f"rule {self.id}: need 1 <= min_days <= window_days")
        return self


def _check_metric_list(v, overview: bool):
    if v is None:
        return v
    seen = set()
    for k in v:
        if k not in METRIC_BY_KEY:
            raise ValueError(f"unknown metric {k!r}")
        if overview and not METRIC_BY_KEY[k].get("overview", True):
            raise ValueError(f"metric {k!r} cannot be shown on the overview")
        if k in seen:
            raise ValueError(f"duplicate metric {k!r}")
        seen.add(k)
    return v


class Settings(BaseModel):
    """Full settings. Also used, with every field optional, for overrides."""
    overview_metrics: List[str]
    patient_metrics: List[str]
    default_range_days: Literal[7, 30, 90]
    flag_lookback_days: int = Field(ge=1, le=30)
    flag_rules: List[FlagRule] = Field(max_length=40)

    @field_validator("overview_metrics")
    @classmethod
    def _ov(cls, v):
        return _check_metric_list(v, True)

    @field_validator("patient_metrics")
    @classmethod
    def _pm(cls, v):
        return _check_metric_list(v, False)

    @field_validator("flag_rules")
    @classmethod
    def _unique_ids(cls, v):
        ids = [r.id for r in v]
        if len(ids) != len(set(ids)):
            raise ValueError("rule ids must be unique")
        return v


class SettingsOverride(BaseModel):
    overview_metrics: Optional[List[str]] = None
    patient_metrics: Optional[List[str]] = None
    default_range_days: Optional[Literal[7, 30, 90]] = None
    flag_lookback_days: Optional[int] = Field(default=None, ge=1, le=30)
    flag_rules: Optional[List[FlagRule]] = Field(default=None, max_length=40)

    @field_validator("overview_metrics")
    @classmethod
    def _ov(cls, v):
        return _check_metric_list(v, True)

    @field_validator("patient_metrics")
    @classmethod
    def _pm(cls, v):
        return _check_metric_list(v, False)


DEFAULTS = Settings(
    overview_metrics=["recovery", "hrv", "resting_hr", "sleep_duration", "steps"],
    patient_metrics=[m["key"] for m in METRICS],
    default_range_days=30,
    flag_lookback_days=7,
    flag_rules=[
        FlagRule(id="hrv_drop", kind="baseline", metric="hrv", direction="below", amount=20, unit="pct", consecutive=2),
        FlagRule(id="rhr_rise", kind="baseline", metric="resting_hr", direction="above", amount=5, unit="abs", consecutive=2),
        FlagRule(id="rr_rise", kind="baseline", metric="respiratory_rate", direction="above", amount=1, unit="abs"),
        FlagRule(id="skin_temp_rise", kind="baseline", metric="skin_temp", direction="above", amount=0.5, unit="abs", consecutive=2),
        FlagRule(id="spo2_low", kind="threshold", metric="spo2", direction="below", amount=92),
        FlagRule(id="short_sleep", kind="threshold", metric="sleep_duration", direction="below", amount=360, consecutive=3),
        FlagRule(id="missing_days", kind="missing", min_days=3, window_days=7),
        FlagRule(id="low_wear", kind="low_wear", min_days=3, window_days=7, enabled=False),
    ],
)


def resolve(own: Optional[dict], group: Optional[dict]) -> Settings:
    merged = DEFAULTS.model_dump()
    for layer in (own, group):
        if layer:
            for k, v in SettingsOverride.model_validate(layer).model_dump(exclude_none=True).items():
                merged[k] = v
    return Settings.model_validate(merged)
