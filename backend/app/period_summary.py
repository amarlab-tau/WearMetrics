"""Day / Week / Month summaries: one record per local day, then totals, averages and change.

Rules (also shown on screen):
  * Days with data: days that have a value for the metric.
  * Totals add up every day with a value (only for additive metrics: steps, distance, calories,
    active and workout time, number of workouts).
  * Daily averages use only days with enough wear (status "ok"); low-wear and no-data days are left out.
  * Change vs the previous period compares the daily averages of the two periods, for measured metrics.
  * Nothing is filled in: a day without a value stays without one.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy import select

from . import db

# key -> (label, unit, additive?, decimals)
METRICS = {
    "steps": ("Steps", "steps", True, 0),
    "distance_km": ("Distance", "km", True, 2),
    "active_kcal": ("Active calories", "kcal", True, 0),
    "total_kcal": ("Total calories", "kcal", True, 0),
    "active_min": ("Active time", "min", True, 0),
    "workout_min": ("Workout time", "min", True, 0),
    "workouts": ("Workouts", "", True, 0),
    "hr_mean": ("Average heart rate", "bpm", False, 0),
    "hr_min": ("Minimum heart rate", "bpm", False, 0),
    "hr_max": ("Maximum heart rate", "bpm", False, 0),
    "rhr_app": ("Resting HR, overnight (calculated by this app)", "bpm", False, 0),
    "hrv": ("HRV, nightly (RMSSD)", "ms", False, 0),
    "breathing": ("Breathing rate, nightly", "br/min", False, 1),
    "sleep_min": ("Sleep duration", "min", False, 0),
    "sleep_deep": ("Deep sleep", "min", False, 0),
    "sleep_rem": ("REM sleep", "min", False, 0),
    "sleep_light": ("Light sleep", "min", False, 0),
    "sleep_awake": ("Awake in bed", "min", False, 0),
    "sleep_interruptions": ("Interruptions (every awakening)", "", False, 0),
    "wear_min": ("Wear time", "min", True, 0),
    "hours_pct": ("Hours with data", "%", False, 0),
}
# Daily values the device reports (not derived by this app): eligible for "vs previous period".
RAW = {"steps", "distance_km", "active_kcal", "total_kcal", "active_min", "workout_min", "workouts",
       "hr_mean", "hr_min", "hr_max", "rhr_app", "hrv", "breathing", "sleep_min", "sleep_deep", "sleep_rem", "sleep_light", "sleep_awake",
       "wear_min"}


def _round(v, d):
    return None if v is None else round(v, d) if d else round(v)


def aggregate(days: List[dict], key: str) -> dict:
    """Total, daily average (good-wear days only) and days with data for one metric over a period."""
    _, _, additive, dec = METRICS[key]
    with_value = [d for d in days if d.get(key) is not None]
    good = [d[key] for d in with_value if d.get("status") == "ok"]
    total = _round(sum(d.get(key) or 0 for d in with_value), dec) if additive and with_value else None
    return {
        "total": total if len(days) > 1 else None,                       # a single day: its value, no total
        "avg": _round(sum(good) / len(good), dec if dec else 1) if good else None,
        "value": _round(with_value[0][key], dec) if len(days) == 1 and with_value else None,
        "days_with_data": len(with_value), "days_averaged": len(good), "days": len(days),
    }


def change(this_avg: Optional[float], prev_avg: Optional[float]) -> Optional[dict]:
    """Change of the daily average vs the previous period: {"pct", "abs"}; None if either is missing."""
    if this_avg is None or prev_avg is None:
        return None
    diff = this_avg - prev_avg
    return {"abs": round(diff, 1), "pct": None if prev_avg == 0 else round(100 * diff / abs(prev_avg))}


def cards(this: List[dict], prev: Optional[List[dict]]) -> Dict[str, dict]:
    out = {}
    for key, (label, unit, additive, _) in METRICS.items():
        a = aggregate(this, key)
        a.update(label=label, unit=unit, additive=additive)
        if prev is not None and key in RAW and len(this) > 1:
            a["change"] = change(a["avg"], aggregate(prev, key)["avg"])
        out[key] = a
    # extremes over the period: lowest minimum / highest maximum (all days with data, not only good wear)
    if len(this) > 1:
        mins = [d["hr_min"] for d in this if d.get("hr_min") is not None]
        maxs = [d["hr_max"] for d in this if d.get("hr_max") is not None]
        out["hr_min"]["lowest"] = min(mins) if mins else None
        out["hr_max"]["highest"] = max(maxs) if maxs else None
    return out


# ------------------------------------------------------------------------------------- per day
def per_day(conn, pid, pd, off: timedelta, first: date, last: date, workouts_known: bool) -> List[dict]:
    """One record per local day in [first, last] from the derived patient data (pd) plus continuous HR,
    workouts and sleep sessions. workouts_known: the device reports workouts, so a day with data and
    no workout counts as 0 (not unknown)."""
    from .ow_sync import _hr_times_values, local_date, local_midnight

    idx = {d["date"]: i for i, d in enumerate(pd.days)}
    val = lambda k, i: None if i is None or not pd.metrics.get(k, {}).get("available") else pd.metrics[k]["series"][i]["value"]  # noqa: E731

    t0, t1 = local_midnight(first, off), local_midnight(last + timedelta(days=1), off)
    hr = defaultdict(list)
    hours = defaultdict(set)
    for at, v in _hr_times_values(conn, pid, t0, t1):
        d = local_date(at, off)
        hr[d].append(float(v))
        hours[d].add((at.astimezone(timezone.utc) + off).hour)

    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == pid)
    wk = defaultdict(list)
    for r in conn.execute(select(db.event_record.c.start_datetime, db.event_record.c.end_datetime, db.event_record.c.duration_seconds)
                          .where(db.event_record.c.data_source_id.in_(srcs), db.event_record.c.category == "workout",
                                 db.event_record.c.start_datetime >= t0, db.event_record.c.start_datetime < t1)):
        secs = r[2] if r[2] is not None else (r[1] - r[0]).total_seconds()
        wk[local_date(r[0], off)].append(secs / 60)
    sleeps = {}
    from .sleep import load as load_stages, stats as stage_stats
    for r in conn.execute(select(db.event_record.c.id, db.event_record.c.start_datetime, db.event_record.c.end_datetime,
                                 db.sleep_details.c.sleep_total_duration_minutes, db.sleep_details.c.sleep_deep_minutes,
                                 db.sleep_details.c.sleep_light_minutes, db.sleep_details.c.sleep_rem_minutes,
                                 db.sleep_details.c.sleep_awake_minutes)
                          .join(db.sleep_details, db.sleep_details.c.record_id == db.event_record.c.id)
                          .where(db.event_record.c.data_source_id.in_(srcs), db.event_record.c.category == "sleep",
                                 db.sleep_details.c.is_nap.is_(False),
                                 db.event_record.c.end_datetime >= t0, db.event_record.c.end_datetime < t1)):
        d = local_date(r.end_datetime, off)
        if d not in sleeps or (r.sleep_total_duration_minutes or 0) > (sleeps[d]["minutes"] or 0):
            tl = load_stages(conn, r.id)
            st = stage_stats(tl, r.start_datetime) if tl else None
            sleeps[d] = {"start": r.start_datetime.isoformat(), "end": r.end_datetime.isoformat(), "minutes": r.sleep_total_duration_minutes,
                         "deep": r.sleep_deep_minutes, "light": r.sleep_light_minutes, "rem": r.sleep_rem_minutes,
                         "awake": r.sleep_awake_minutes, "interruptions": st["interruptions"] if st else None}

    out, d = [], first
    while d <= last:
        i = idx.get(d.isoformat())
        day = pd.days[i] if i is not None else {"status": "missing", "wear_minutes": 0, "window_minutes": None}
        h = hr.get(d)
        win_h = (day.get("window_minutes") or 0) / 60
        sl = sleeps.get(d)
        out.append({
            "date": d.isoformat(), "status": day["status"] if i is not None else "outside",
            "wear_min": None if day["status"] == "missing" else day.get("wear_minutes"),
            "window_min": day.get("window_minutes"),
            "hours_pct": round(100 * len(hours[d]) / max(1, round(win_h))) if h and win_h else None,
            "steps": val("steps", i), "distance_km": val("distance", i), "active_kcal": val("active_energy", i),
            "total_kcal": val("total_energy", i), "active_min": val("active_minutes", i),
            "workout_min": round(sum(wk[d]), 1) if wk.get(d) else (0 if workouts_known and day["status"] != "missing" else None),
            "workouts": len(wk[d]) if wk.get(d) else (0 if workouts_known and day["status"] != "missing" else None),
            "hr_mean": round(sum(h) / len(h), 1) if h else val("day_avg_hr", i),
            "hr_min": min(h) if h else None, "hr_max": max(h) if h else None,
            "rhr_app": val("resting_hr_app", i), "rhr_device": val("resting_hr", i),
            "hrv": val("hrv", i), "breathing": val("respiratory_rate", i),
            "sleep_min": val("sleep_duration", i),
            "sleep_start": sl["start"] if sl else None, "sleep_end": sl["end"] if sl else None,
            "sleep_deep": sl["deep"] if sl else None, "sleep_light": sl["light"] if sl else None,
            "sleep_rem": sl["rem"] if sl else None, "sleep_awake": sl["awake"] if sl else None,
            "sleep_interruptions": sl["interruptions"] if sl else None,
        })
        d += timedelta(days=1)
    return out
