"""Versioned derivations: daily assembly, data quality, personal baselines and flag rules.

Principles:
  * A day with no record stays a gap. Nothing is imputed, interpolated or smoothed.
  * A metric the device does not provide is "not available" (na), never "missing".
  * Baselines use the patient's own prior good-wear days only (no look-ahead).
  * Flags are descriptive (rule matched); they are not clinical interpretation.

Baseline: median of up to 28 prior good-wear days with a value; at least 14 needed, else "building".
Band: median ± max(2 × 1.4826 × MAD, metric floor).
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Dict, List, Optional

from sqlalchemy import and_, select

from . import db
from .capabilities import for_device
from .catalog import METRICS, METRIC_BY_KEY, PROVIDERS, display_for
from .prefs import FlagRule, Settings

DERIVATION_VERSION = "daily-derive/0.3.0"
WINDOW_DAYS = 90
BASELINE_MAX = 28
BASELINE_MIN = 14
BAND_K = 2.0
LOW_WEAR_BELOW = 0.80
SPOT_MAX_WINDOW = 300  # series samples with window_seconds <= 5 min are spot tests


def as_of_date() -> date:
    """Last complete day (UTC). Days after the last sync are shown as 'no record', not hidden."""
    return datetime.now(timezone.utc).date() - timedelta(days=1)


@dataclass
class PatientData:
    days: List[dict]                 # one per calendar day in window, oldest first
    metrics: Dict[str, dict]         # key -> {available, ..., series:[...]}
    provider: str
    extras: List[dict]               # available from the device but not shown as a daily metric


def _round(v, d):
    return None if v is None else round(float(v), d)


def series_key(code: str, window_seconds) -> str:
    """Canonical ow_target for a stored series sample (shared with the capability tests)."""
    spot = window_seconds is not None and window_seconds <= SPOT_MAX_WINDOW
    return f"series:{code}@spot" if spot else f"series:{code}"


def load_patient(conn, patient_id, provider: str, device_model: str, enrolled_on: date,
                 as_of: Optional[date] = None, is_seed: bool = False) -> PatientData:
    as_of = as_of or as_of_date()
    start = max(enrolled_on, as_of - timedelta(days=WINDOW_DAYS - 1))
    t0 = datetime.combine(start, datetime.min.time(), timezone.utc)
    t1 = datetime.combine(as_of + timedelta(days=1), datetime.min.time(), timezone.utc)
    caps = for_device(conn, provider, device_model)

    wear = {
        r.date: r for r in conn.execute(
            select(db.daily_wear).where(and_(db.daily_wear.c.patient_id == patient_id,
                                             db.daily_wear.c.date >= start, db.daily_wear.c.date <= as_of))
        )
    }

    series: Dict[str, Dict[date, list]] = {}
    q = (
        select(db.series_type_definition.c.code, db.series_sample.c.recorded_at, db.series_sample.c.value,
               db.series_sample.c.window_seconds)
        .join(db.series_type_definition, db.series_sample.c.series_type_definition_id == db.series_type_definition.c.id)
        .join(db.data_source, db.series_sample.c.data_source_id == db.data_source.c.id)
        .where(db.data_source.c.user_id == patient_id, db.series_sample.c.recorded_at >= t0,
               db.series_sample.c.recorded_at < t1)
    )
    for code, at, value, window in conn.execute(q):
        series.setdefault(series_key(code, window), {}).setdefault(at.astimezone(timezone.utc).date(), []).append(float(value))

    scores: Dict[str, Dict[date, tuple]] = {}
    q = select(db.health_score.c.category, db.health_score.c.recorded_at, db.health_score.c.value,
               db.health_score.c.components).where(
        db.health_score.c.user_id == patient_id, db.health_score.c.recorded_at >= t0, db.health_score.c.recorded_at < t1)
    for cat, at, value, comps in conn.execute(q):
        scores.setdefault(cat, {})[at.astimezone(timezone.utc).date()] = (None if value is None else float(value), comps or {})

    sleeps: Dict[date, dict] = {}
    q = (
        select(db.event_record.c.end_datetime, db.event_record.c.start_datetime, db.sleep_details)
        .join(db.sleep_details, db.sleep_details.c.record_id == db.event_record.c.id)
        .join(db.data_source, db.event_record.c.data_source_id == db.data_source.c.id)
        .where(db.data_source.c.user_id == patient_id, db.event_record.c.category == "sleep",
               db.sleep_details.c.is_nap.is_(False), db.event_record.c.end_datetime >= t0,
               db.event_record.c.end_datetime < t1)
    )
    for r in conn.execute(q).mappings():
        sleeps[r["end_datetime"].astimezone(timezone.utc).date()] = dict(r)

    # ---- day skeleton + data quality
    days = []
    d = start
    while d <= as_of:
        w = wear.get(d)
        if w is None:
            days.append({"date": d.isoformat(), "status": "missing", "wear_coverage": 0.0, "wear_minutes": 0,
                         "window_minutes": None, "sleep_window": None})
        else:
            cov = w.wear_minutes / w.window_minutes if w.window_minutes else 0.0
            s = sleeps.get(d)
            days.append({
                "date": d.isoformat(),
                "status": "ok" if cov >= LOW_WEAR_BELOW else "low_wear",
                "wear_coverage": round(cov, 3), "wear_minutes": w.wear_minutes, "window_minutes": w.window_minutes,
                "sleep_window": None if not s else {
                    "start": s["start_datetime"].astimezone(timezone.utc).strftime("%H:%M"),
                    "end": s["end_datetime"].astimezone(timezone.utc).strftime("%H:%M")},
            })
        d += timedelta(days=1)

    def lookup(target: str, dt: date):
        kind, _, name = target.partition(":")
        if kind == "series":
            vals = series.get(target, {}).get(dt)
            return None if not vals else sum(vals) / len(vals)  # several spot tests in a day: their mean
        if kind == "health_score":
            v = scores.get(name, {}).get(dt)
            return None if not v else v[0]
        if kind == "health_score_component":
            cat, _, key = name.partition(":")
            v = scores.get(cat, {}).get(dt)
            c = None if not v else v[1].get(key)
            return None if c is None else float(c)
        if kind == "sleep":
            s = sleeps.get(dt)
            return None if not s or s.get(name) is None else float(s[name])
        return None

    metrics = {}
    for m in METRICS:
        cap = caps.get(m["key"])
        if cap and cap["available"] and is_seed and not cap["in_demo"]:
            cap = {**cap, "available": False, "na_reason": "Not part of the synthetic demo data."}
        if not cap or not cap["available"]:
            metrics[m["key"]] = {"available": False,
                                 "na_reason": (cap or {}).get("na_reason") or "No capability entry for this device.",
                                 "verification": (cap or {}).get("verification"), "source_url": (cap or {}).get("source_url")}
            continue
        disp = display_for(m["key"], provider)
        entry = {
            "available": True, "label": cap["algorithm_label"], "unit": m.get("unit") or cap["stored_unit"] or "",  # metric's display unit; vendor scales otherwise
            "vendor_unit": cap["unit"], "granularity": cap["granularity"], "field": cap["vendor_field"],
            "endpoint": cap["vendor_endpoint"], "store": cap["ow_target"], "owner": cap["algorithm_owner"],
            "verification": cap["verification"], "source_url": cap["source_url"], "note": cap["note"],
            "verified_on": cap["verified_on"].isoformat() if cap["verified_on"] else None,
            "decimals": disp["decimals"], "floor": disp["floor"], "bounds": disp["bounds"], "series": [],
        }
        spot = cap["granularity"] == "spot_test"
        for day in days:
            dt = date.fromisoformat(day["date"])
            if m["kind"] == "stages":
                s = sleeps.get(dt)
                val = None if not s or s.get("sleep_deep_minutes") is None else {
                    "deep": s["sleep_deep_minutes"], "light": s["sleep_light_minutes"],
                    "rem": s["sleep_rem_minutes"], "awake": s["sleep_awake_minutes"]}
            else:
                raw = lookup(cap["ow_target"], dt)
                val = _round(None if raw is None else raw * m.get("scale", 1), disp["decimals"])
            if day["status"] == "missing" and val is None:
                state = "missing"
            elif val is None:
                state = "no_test" if spot else "withheld"
            else:
                state = None
            entry["series"].append({"date": day["date"], "value": val, "state": state, "baseline": None})
        if m["kind"] == "line":
            _baseline(entry, days)
        metrics[m["key"]] = entry

    extras = [{"metric": k, "label": c["algorithm_label"], "granularity": c["granularity"], "note": c["note"]}
              for k, c in sorted(caps.items()) if c["available"] and k not in METRIC_BY_KEY]
    return PatientData(days=days, metrics=metrics, provider=provider, extras=extras)


def _baseline(entry: dict, days: List[dict]) -> None:
    floor = entry["floor"]
    good: List[float] = []
    for i, pt in enumerate(entry["series"]):
        ref = good[-BASELINE_MAX:]
        if len(ref) >= BASELINE_MIN:
            med = median(ref)
            mad = median([abs(v - med) for v in ref])
            half = max(BAND_K * 1.4826 * mad, floor)
            lo_b, hi_b = entry.get("bounds") or (None, None)
            lo = med - half if lo_b is None else max(lo_b, med - half)
            hi = med + half if hi_b is None else min(hi_b, med + half)
            pt["baseline"] = {"median": round(med, 3), "lo": round(lo, 3), "hi": round(hi, 3), "n": len(ref)}
        if pt["state"] is None:  # has a value
            if days[i]["status"] == "low_wear":
                pt["state"] = "not_evaluated"
            elif not pt["baseline"]:
                pt["state"] = "building"
            elif pt["value"] > pt["baseline"]["hi"]:
                pt["state"] = "above"
            elif pt["value"] < pt["baseline"]["lo"]:
                pt["state"] = "below"
            else:
                pt["state"] = "within"
        if days[i]["status"] == "ok" and pt["value"] is not None:
            good.append(pt["value"])


# ------------------------------------------------------------------------------------ flag rules
def _day_condition(rule: FlagRule, pd: PatientData) -> Optional[List[bool]]:
    """Per-day truth of the rule's base condition, or None if not applicable to this device."""
    days = pd.days
    if rule.kind in ("missing", "low_wear"):
        target = "missing" if rule.kind == "missing" else "low_wear"
        out = []
        for i in range(len(days)):
            lo = max(0, i - rule.window_days + 1)
            out.append(sum(1 for d in days[lo:i + 1] if d["status"] == target) >= rule.min_days)
        return out
    m = pd.metrics.get(rule.metric)
    if not m or not m["available"]:
        return None
    out = []
    for i, pt in enumerate(m["series"]):
        ok = days[i]["status"] == "ok" and pt["value"] is not None
        v, b = pt["value"], pt["baseline"]
        if not ok:
            out.append(False)
        elif rule.kind == "outside_band":
            out.append(pt["state"] in (("above", "below") if rule.direction == "either" else (rule.direction,)))
        elif rule.kind == "threshold":
            out.append(v < rule.amount if rule.direction == "below" else v > rule.amount)
        else:  # baseline
            if not b:
                out.append(False)
                continue
            med = b["median"]
            delta = abs(med) * rule.amount / 100 if rule.unit == "pct" else rule.amount
            out.append(v <= med - delta if rule.direction == "below" else v >= med + delta)
    return out


def evaluate_rules(pd: PatientData, settings: Settings, as_of: Optional[date] = None) -> List[dict]:
    as_of = as_of or as_of_date()
    results = []
    for rule in settings.flag_rules:
        if not rule.enabled:
            continue
        cond = _day_condition(rule, pd)
        if cond is None:
            results.append({"rule_id": rule.id, "applicable": False, "metric": rule.metric,
                            "na_reason": pd.metrics.get(rule.metric, {}).get("na_reason"), "fired_dates": [], "active": False})
            continue
        need = rule.consecutive if rule.kind not in ("missing", "low_wear") else 1
        fired, streak = [], 0
        for i, c in enumerate(cond):
            streak = streak + 1 if c else 0
            if streak >= need:
                fired.append(pd.days[i]["date"])
        cutoff = (as_of - timedelta(days=settings.flag_lookback_days - 1)).isoformat()
        recent = [d for d in fired if d >= cutoff]
        results.append({"rule_id": rule.id, "applicable": True, "metric": rule.metric, "fired_dates": fired,
                        "active": bool(recent), "last_fired": fired[-1] if fired else None})
    return results


def mark_rule_days(pd: PatientData, rule_results: List[dict]) -> None:
    for r in rule_results:
        if r["metric"] and r["applicable"]:
            dates = set(r["fired_dates"])
            for pt in pd.metrics[r["metric"]]["series"]:
                if pt["date"] in dates:
                    pt.setdefault("rules", []).append(r["rule_id"])


# ------------------------------------------------------------------------------------ overview
def overview_row(pd: PatientData, settings: Settings, as_of: Optional[date] = None) -> dict:
    as_of = as_of or as_of_date()
    last7 = pd.days[-7:]
    wear7 = {s: sum(1 for d in last7 if d["status"] == s) for s in ("ok", "low_wear", "missing")}
    metrics = {}
    for key in settings.overview_metrics:
        m = pd.metrics[key]
        if not m["available"]:
            metrics[key] = {"available": False, "na_reason": m["na_reason"]}
            continue
        latest = next((p for p in reversed(m["series"]) if p["value"] is not None), None)
        item = {"available": True, "label": m["label"], "unit": m["unit"], "decimals": m["decimals"],
                "spark": [p["value"] for p in m["series"][-30:]], "value": None}
        if latest:
            b = latest["baseline"]
            item.update({
                "value": latest["value"], "date": latest["date"], "state": latest["state"],
                "days_ago": (as_of - date.fromisoformat(latest["date"])).days,
                "baseline": b["median"] if b else None,
                "delta": round(latest["value"] - b["median"], 3) if b else None,
                "delta_pct": round(100 * (latest["value"] - b["median"]) / abs(b["median"]), 1) if b and b["median"] else None,
            })
        metrics[key] = item
    return {"wear7": wear7, "wear7_days": [{"date": d["date"], "status": d["status"]} for d in last7], "metrics": metrics}


def provider_info(provider: str) -> dict:
    return PROVIDERS[provider]
