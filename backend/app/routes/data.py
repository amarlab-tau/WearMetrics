"""Clinical data endpoints. Every query is scoped to the caller's assigned groups."""
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select

from .. import db
from ..auth import audit, current_account, get_conn, group_ids_for, patient_if_allowed
from ..capabilities import all_rows
from ..catalog import PATIENT_PROVIDER_LABELS, PROVIDERS, public_catalog
from ..derive import DERIVATION_VERSION, as_of_date, evaluate_rules, load_patient, mark_rule_days, overview_row
from ..prefs import resolve
from ..filters import OverviewFilter, matches, parse as parse_filters, wear_pct
from ..medical import PeriodModel, latest_weight, period as make_period, summary as medical_summary
from .connection import connection_view
from ..ow_sync import invite_view, latest_invite

router = APIRouter(prefix="/api", tags=["data"])


def _settings_for(conn, account_id, group_id):
    own = conn.execute(select(db.clinician_settings.c.settings).where(db.clinician_settings.c.account_id == account_id)).scalar()
    grp = conn.execute(select(db.clinician_group_settings.c.settings).where(
        db.clinician_group_settings.c.account_id == account_id, db.clinician_group_settings.c.group_id == group_id)).scalar()
    return resolve(own, grp), grp is not None


def _device(conn, patient_id):
    r = conn.execute(
        select(db.data_source.c.provider, db.data_source.c.device_model, db.data_source.c.software_version,
               db.data_source.c.device_id, db.data_source.c.source, db.user_connection.c.last_synced_at,
               db.user_connection.c.status)
        .join(db.user_connection, db.user_connection.c.id == db.data_source.c.user_connection_id)
        .where(db.data_source.c.user_id == patient_id)
        .order_by(db.data_source.c.device_model.is_(None))  # a source with a known model first
    ).mappings().first()
    if not r:
        return None
    meta = PROVIDERS.get(r["provider"]) or {"vendor": PATIENT_PROVIDER_LABELS.get(r["provider"], r["provider"]),
                                            "connector": "via Open Wearables"}
    return {**dict(r), "device_model": r["device_model"] or f"{meta['vendor']} (model not reported)",
            "model_key": r["device_model"] or "*", "vendor": meta["vendor"], "connector": meta["connector"],
            "real": r["source"] == "open_wearables"}


def _is_seed(conn, patient_id) -> bool:
    return bool(conn.execute(select(db.ow_user.c.is_seed).where(db.ow_user.c.id == patient_id)).scalar())


def _window(conn, p, real: bool):
    """(as_of, start floor) for the charts. Demo patients: last complete UTC day from enrolment.
    Real patients: up to today (partial) and back to their first synced day, even before enrolment,
    so a vendor's history can serve as the baseline."""
    if not real:
        return as_of_date(), p["enrolled_on"]
    from ..ow_sync import local_date, patient_offset
    today = local_date(datetime.now(timezone.utc), patient_offset(conn, p["id"]))
    first = conn.execute(select(func.min(db.daily_wear.c.date)).where(db.daily_wear.c.patient_id == p["id"])).scalar()
    return today, min(p["enrolled_on"], first or p["enrolled_on"])


def _awaiting(p) -> dict:
    """A patient with no device data yet (not connected, pending or in error)."""
    return {"id": str(p["id"]), "label": p["label"], "enrolled_on": p["enrolled_on"].isoformat(),
            "device_provider": p["device_provider"], "device_label": PATIENT_PROVIDER_LABELS[p["device_provider"]],
            "connection_status": p["connection_status"], "open_wearables_user_id": p["open_wearables_user_id"],
            "connection_message": p.get("connection_message"),
            "created_at": p["created_at"].isoformat() if p["created_at"] else None}


@router.get("/catalog")
def catalog(acct=Depends(current_account)):
    return public_catalog()


@router.get("/capabilities")
def capabilities(acct=Depends(current_account), conn=Depends(get_conn)):
    """The verified provider-capability table (reference data; no patient data)."""
    rows = all_rows(conn)
    for r in rows:
        r["verified_on"] = r["verified_on"].isoformat() if r["verified_on"] else None
    return rows


@router.get("/overview")
def overview(request: Request, f: OverviewFilter = Depends(parse_filters), acct=Depends(current_account),
             conn=Depends(get_conn)):
    """Groups and patients; optional filters (see app/filters.py) are applied here, on the server."""
    from .medical import patient_today
    gids = group_ids_for(conn, acct["id"])
    total = matched = 0
    as_of = as_of_date()
    groups = []
    viewed = []
    if gids:
        grows = conn.execute(select(db.program_group).where(db.program_group.c.id.in_(gids)).order_by(db.program_group.c.name)).mappings()
        for g in grows:
            settings, overridden = _settings_for(conn, acct["id"], g["id"])
            patients, awaiting, n_group = [], [], 0
            for p in conn.execute(select(db.patient).where(db.patient.c.group_id == g["id"]).order_by(db.patient.c.label)).mappings():
                total += 1
                n_group += 1
                attrs = medical_summary(p, latest_weight(conn, p["id"]), patient_today(conn, p["id"]))
                dev = _device(conn, p["id"]) if p["connection_status"] == "connected" else None
                if dev and dev["real"] and not conn.execute(select(db.daily_wear.c.date).where(
                        db.daily_wear.c.patient_id == p["id"]).limit(1)).first():
                    dev = None  # connected, but nothing synced yet
                if not dev:
                    # Registered but no device data yet: listed separately, never as "missing data".
                    if f.active and not matches({"flags": [], "attrs": attrs, "device_provider": p["device_provider"],
                                                 "connection_status": p["connection_status"], "wear_pct": None}, f):
                        continue
                    awaiting.append({**_awaiting(p), "invite": invite_view(latest_invite(conn, p["id"])), "attrs": attrs})
                    viewed.append(str(p["id"]))
                    matched += 1
                    continue
                p_as_of, p_start = _window(conn, p, dev["real"])
                pd = load_patient(conn, p["id"], dev["provider"], dev["model_key"], p_start, p_as_of, is_seed=not dev["real"])
                rules = evaluate_rules(pd, settings, p_as_of)
                wear = wear_pct(pd.days, f.wear_days)
                if f.active and not matches({"flags": [r["rule_id"] for r in rules if r["active"]], "attrs": attrs,
                                             "device_provider": p["device_provider"], "connection_status": p["connection_status"],
                                             "wear_pct": wear}, f):
                    continue
                matched += 1
                patients.append({
                    "attrs": attrs, "wear_pct": wear,
                    "id": str(p["id"]), "label": p["label"], "enrolled_on": p["enrolled_on"].isoformat(),
                    "device": dev, "real": dev["real"], **overview_row(pd, settings, p_as_of),
                    "flags": [r for r in rules if r["active"]],
                })
                viewed.append(str(p["id"]))
            groups.append({"id": g["id"], "name": g["name"], "description": g["description"],
                           "settings": settings.model_dump(), "has_override": overridden, "patients": patients,
                           "awaiting": awaiting, "total_patients": n_group})
    audit("view_overview", request, acct, detail={"patient_ids": viewed, "group_ids": sorted(gids),
                                                  "filter": f.model_dump(exclude_defaults=True) if f.active else None})
    return {"as_of": as_of.isoformat(), "derivation_version": DERIVATION_VERSION, "groups": groups,
            "filter": {"active": f.active, "matched": matched, "total": total, "wear_days": f.wear_days}}


@router.get("/patients/{patient_id}")
def patient_detail(patient_id: UUID, request: Request, pq: PeriodModel = Depends(), acct=Depends(current_account),
                   conn=Depends(get_conn)):
    """pq: the Day / Week / Month period on screen (rolling 1 / 7 / 30 days ending on pq.end).
    Baselines stay rolling (28 good days before each day); flags are also reported per period."""
    from .medical import medical_view
    p = patient_if_allowed(conn, acct, patient_id)
    if not p:
        audit("patient_access_denied", request, acct, patient_id=patient_id)
        raise HTTPException(404, "Patient not found.")  # 404, not 403: do not reveal existence
    settings, overridden = _settings_for(conn, acct["id"], p["group_id"])
    seed = _is_seed(conn, patient_id)
    dev = _device(conn, patient_id) if p["connection_status"] == "connected" else None
    has_data = dev is not None and (not dev["real"] or conn.execute(select(db.daily_wear.c.date).where(
        db.daily_wear.c.patient_id == patient_id).limit(1)).first() is not None)
    if not has_data:
        audit("view_patient", request, acct, patient_id=patient_id, group_id=p["group_id"])
        return {"patient": {**_awaiting(p), "group_id": p["group_id"], "group_name": p["group_name"]},
                "device": dev, "connected": False, "real": not seed, "as_of": as_of_date().isoformat(),
                "connection": None if seed else connection_view(conn, p), "medical": medical_view(conn, p),
                "settings": settings.model_dump(), "has_override": overridden}
    as_of, start = _window(conn, p, dev["real"])
    pd = load_patient(conn, patient_id, dev["provider"], dev["model_key"], start, as_of, is_seed=not dev["real"])
    rules = evaluate_rules(pd, settings, as_of)
    mark_rule_days(pd, rules)
    med = medical_view(conn, p)
    age = med["summary"]["age"]
    first_day = date.fromisoformat(pd.days[0]["date"]) if pd.days else as_of
    end = min(max(pq.end or as_of, first_day), as_of)
    per = make_period(pq.scope, end)
    per["first_available"], per["last_available"] = first_day.isoformat(), as_of.isoformat()
    for r in rules:
        r["period_dates"] = [d for d in r["fired_dates"] if per["start"] <= d <= per["end"]]
    audit("view_patient", request, acct, patient_id=patient_id, group_id=p["group_id"])
    return {
        "patient": {"id": str(patient_id), "label": p["label"], "group_id": p["group_id"], "group_name": p["group_name"],
                    "enrolled_on": p["enrolled_on"].isoformat(), "age": age,
                    "sex": {"female": "F", "male": "M", "other": "other"}.get(med["summary"]["sex"])},
        "medical": med, "period": per,
        "device": dev, "connected": True, "real": dev["real"],
        "connection": connection_view(conn, p) if dev["real"] else None,
        "workouts": _workouts(conn, patient_id, start) if dev["real"] else None, "as_of": as_of.isoformat(), "derivation_version": DERIVATION_VERSION,
        "settings": settings.model_dump(), "has_override": overridden,
        "days": pd.days, "metrics": pd.metrics, "rules": rules, "device_extras": pd.extras,
    }


def _workouts(conn, patient_id, start) -> list:
    t0 = datetime.combine(start, time(0), timezone.utc)
    q = (select(db.event_record.c.id, db.event_record.c.type, db.event_record.c.start_datetime, db.event_record.c.end_datetime,
                db.event_record.c.duration_seconds, db.event_record.c.source_name, db.workout_details)
         .join(db.data_source, db.data_source.c.id == db.event_record.c.data_source_id)
         .outerjoin(db.workout_details, db.workout_details.c.record_id == db.event_record.c.id)
         .where(db.data_source.c.user_id == patient_id, db.event_record.c.category == "workout",
                db.event_record.c.start_datetime >= t0)
         .order_by(db.event_record.c.start_datetime.desc()).limit(100))
    out = []
    for r in conn.execute(q).mappings():
        num = lambda v: None if v is None else float(v)  # noqa: E731
        out.append({"type": r["type"], "start": r["start_datetime"].isoformat(), "end": r["end_datetime"].isoformat(),
                    "duration_seconds": r["duration_seconds"], "provider": r["source_name"],
                    "heart_rate_avg": num(r["heart_rate_avg"]), "heart_rate_max": num(r["heart_rate_max"]),
                    "energy_burned": num(r["energy_burned"]), "distance": num(r["distance"]), "steps": r["steps_count"]})
    return out


@router.get("/patients/{patient_id}/day")
def day_view(patient_id: UUID, day: date, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    """One local day: continuous HR, worn / not-worn / not-yet-synced periods, sleep, workouts, last sync,
    min HR during sleep (or the night), max HR, and the day's measured totals."""
    from ..ow_sync import (NIGHT_HOURS, _hr_times_values, fmt_offset, local_midnight, lowest_rolling_mean,
                           patient_offset, wear_intervals)
    p = patient_if_allowed(conn, acct, patient_id)
    if not p:
        audit("patient_access_denied", request, acct, patient_id=patient_id)
        raise HTTPException(404, "Patient not found.")
    off = patient_offset(conn, patient_id)
    t0, t1 = local_midnight(day, off), local_midnight(day + timedelta(days=1), off)
    iso = lambda d: d.isoformat()  # noqa: E731
    rows = _hr_times_values(conn, patient_id, t0 - timedelta(hours=12), t1 + timedelta(hours=12))
    samples = [(a, float(v)) for a, v in rows]
    in_day = [(a, v) for a, v in samples if t0 <= a < t1]
    hr_id = conn.execute(select(db.series_type_definition.c.id).where(db.series_type_definition.c.code == "heart_rate")).scalar()
    first_sample, last_sample = conn.execute(select(func.min(db.series_sample.c.recorded_at), func.max(db.series_sample.c.recorded_at)).where(
        db.series_sample.c.data_source_id.in_(select(db.data_source.c.id).where(db.data_source.c.user_id == patient_id)),
        db.series_sample.c.series_type_definition_id == hr_id, db.series_sample.c.window_seconds.is_(None))).one()  # data span, any day
    conn_row = conn.execute(select(db.user_connection.c.last_synced_at).where(db.user_connection.c.user_id == patient_id)).first()
    last_sync = conn_row[0] if conn_row else None
    horizon = min(t1, last_sample) if last_sample else t0          # data exists up to here
    worn = [(max(a, t0), min(b, horizon)) for a, b in wear_intervals([a for a, _ in samples]) if b > t0 and a < horizon]
    begin = max(t0, first_sample) if first_sample else t0          # before the first data ever: unknown, not "not worn"
    not_worn, cur = [], begin
    for a, b in worn:
        if a > cur:
            not_worn.append((cur, a))
        cur = max(cur, b)
    if horizon > cur:
        not_worn.append((cur, horizon))
    if not samples:
        not_worn = []  # no continuous HR at all for this patient: nothing to infer from

    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == patient_id)
    ev = lambda cat: conn.execute(  # noqa: E731
        select(db.event_record, db.sleep_details, db.workout_details)
        .outerjoin(db.sleep_details, db.sleep_details.c.record_id == db.event_record.c.id)
        .outerjoin(db.workout_details, db.workout_details.c.record_id == db.event_record.c.id)
        .where(db.event_record.c.data_source_id.in_(srcs), db.event_record.c.category == cat,
               db.event_record.c.end_datetime > t0, db.event_record.c.start_datetime < t1)
        .order_by(db.event_record.c.start_datetime)).mappings().all()
    num = lambda v: None if v is None else float(v)  # noqa: E731
    sleeps = [{"record_id": r["id"], "start": iso(r["start_datetime"]), "end": iso(r["end_datetime"]), "nap": bool(r["is_nap"]),
               "in_bed_minutes": r["sleep_time_in_bed_minutes"], "awake_minutes": r["sleep_awake_minutes"],
               "minutes": r["sleep_total_duration_minutes"],
               "stages": None if r["sleep_deep_minutes"] is None else {
                   "deep": r["sleep_deep_minutes"], "light": r["sleep_light_minutes"], "rem": r["sleep_rem_minutes"],
                   "awake": r["sleep_awake_minutes"]}} for r in ev("sleep")]
    workouts = [{"start": iso(r["start_datetime"]), "end": iso(r["end_datetime"]), "type": r["type"],
                 "duration_seconds": r["duration_seconds"], "heart_rate_avg": num(r["heart_rate_avg"]),
                 "heart_rate_max": num(r["heart_rate_max"]), "energy_burned": num(r["energy_burned"])} for r in ev("workout")]

    # Min HR during sleep (device sleep sessions); without them, during the night window 00-07 local.
    sleep_spans = [(datetime.fromisoformat(x["start"]), datetime.fromisoformat(x["end"])) for x in sleeps if not x["nap"]]
    night = (t0 + timedelta(hours=NIGHT_HOURS[0]), t0 + timedelta(hours=NIGHT_HOURS[1]))
    spans, basis = (sleep_spans, "sleep") if sleep_spans else ([night], "night")
    asleep = [(a, v) for a, v in in_day if any(s <= a < e for s, e in spans)]
    min_hr = min(asleep, key=lambda x: x[1]) if asleep else None
    max_hr = max(in_day, key=lambda x: x[1]) if in_day else None
    low30 = lowest_rolling_mean([x for x in samples if night[0] <= x[0] < night[1]], *night)

    # The night that ended on this day (what the daily sleep metric reports for this date).
    main_sleep = max((x for x in sleeps if not x["nap"] and t0 <= datetime.fromisoformat(x["end"]) < t1),
                     key=lambda x: x["minutes"] or 0, default=None)
    if main_sleep:
        main_sleep = {**main_sleep, **_night_details(conn, patient_id, main_sleep, day, with_series=True)}
        prev = _main_sleep_ending(conn, patient_id, day - timedelta(days=1), off)
        main_sleep["previous"] = None if not prev else _night_details(conn, patient_id, prev, day - timedelta(days=1), with_series=False)
    for x in sleeps:
        x.pop("record_id", None)
    audit("view_patient_day", request, acct, patient_id=patient_id, group_id=p["group_id"], detail={"day": day.isoformat()})
    pt = lambda x: None if not x else {"t": iso(x[0] if isinstance(x, tuple) else x), "bpm": round(x[1])}  # noqa: E731
    return {
        "day": day.isoformat(), "utc_offset": fmt_offset(off), "start": iso(t0), "end": iso(t1),
        "intraday": bool(samples), "samples": [{"t": iso(a), "bpm": v} for a, v in in_day],
        "worn": [{"start": iso(a), "end": iso(b)} for a, b in worn],
        "not_worn": [{"start": iso(a), "end": iso(b)} for a, b in not_worn],
        "data_from": iso(first_sample) if first_sample else None, "data_until": iso(last_sample) if last_sample else None, "last_synced_at": iso(last_sync) if last_sync else None,
        "sleeps": sleeps, "workouts": workouts,
        "min_hr": pt(min_hr) and {**pt(min_hr), "basis": basis}, "max_hr": pt(max_hr),
        "main_sleep": None if not main_sleep else {k: v for k, v in main_sleep.items() if k != "record_id"},
        "sleep_source": (_device(conn, patient_id) or {}).get("vendor"),
        "resting_hr_app_window": iso(low30[1]) if low30 else None,
    }


DAILY_TOTALS = {"steps", "distance_km", "active_kcal", "total_kcal", "active_min"}
CARD_METRIC = {"steps": "steps", "distance_km": "distance", "active_kcal": "active_energy", "total_kcal": "total_energy",
               "active_min": "active_minutes", "rhr_app": "resting_hr_app", "sleep_min": "sleep_duration",
               "hrv": "hrv", "breathing": "respiratory_rate"}


@router.get("/patients/{patient_id}/summary")
def period_summary(patient_id: UUID, request: Request, pq: PeriodModel = Depends(), acct=Depends(current_account),
                   conn=Depends(get_conn)):
    """Summary cards, one record per day for the charts, and workouts for a Day / Week / Month period.
    Totals add every day with a value; daily averages use good-wear days only; change compares the
    daily averages with the previous period of the same length. See app/period_summary.py."""
    from ..capabilities import for_device
    from ..ow_sync import local_date, patient_offset
    from ..period_summary import cards, per_day
    p = patient_if_allowed(conn, acct, patient_id)
    if not p:
        audit("patient_access_denied", request, acct, patient_id=patient_id)
        raise HTTPException(404, "Patient not found.")
    dev = _device(conn, patient_id) if p["connection_status"] == "connected" else None
    if not dev:
        raise HTTPException(409, "No device data for this patient yet.")
    real = dev["real"]
    as_of, floor = _window(conn, p, real)
    end = min(pq.end or as_of, as_of)
    per = make_period(pq.scope, end)
    n = per["days"]
    start = date.fromisoformat(per["start"])
    prev_start, prev_end = start - timedelta(days=n), start - timedelta(days=1)
    pd = load_patient(conn, patient_id, dev["provider"], dev["model_key"], min(floor, prev_start), end, is_seed=not real)
    off = patient_offset(conn, patient_id) if real else timedelta(0)
    caps = for_device(conn, dev["provider"], dev["model_key"])
    wcap = caps.get("workouts") or {}
    workouts_known = bool(wcap.get("available") and (real or wcap.get("in_demo")))
    rows = per_day(conn, patient_id, pd, off, prev_start, end, workouts_known)
    this = [r for r in rows if r["date"] >= per["start"]]
    prev = [r for r in rows if r["date"] < per["start"]]
    if not any(r["status"] in ("ok", "low_wear") for r in prev):
        prev = None                                    # nothing to compare with
    c = cards(this, prev if n > 1 else None)

    vendor = dev["vendor"]
    hr_samples = any(r["hr_min"] is not None for r in rows)
    chr_cap = caps.get("continuous_hr") or {}
    for key, card in c.items():
        m = pd.metrics.get(CARD_METRIC.get(key, ""), {})
        src, why = m.get("label"), None
        if key in CARD_METRIC and not m.get("available", False):
            src, why = None, m.get("na_reason")
        elif key in ("workouts", "workout_min"):
            src = wcap.get("algorithm_label") if workouts_known else None
            why = None if workouts_known else (wcap.get("na_reason") or "Workouts are not in the synthetic demo data." if not real else wcap.get("na_reason"))
        elif key in ("hr_mean", "hr_min", "hr_max"):
            if hr_samples:
                src = f"Calculated by this app from {chr_cap.get('algorithm_label') or vendor + ' continuous heart rate'}"
            elif key == "hr_mean" and pd.metrics.get("day_avg_hr", {}).get("available"):
                src = pd.metrics["day_avg_hr"]["label"]
            else:
                why = (chr_cap.get("na_reason") if chr_cap and not chr_cap.get("available") else
                       "The synthetic demo data has no continuous heart rate." if not real else
                       "No continuous heart rate in this period.")
        elif key.startswith("sleep_") and key != "sleep_min":
            sm = pd.metrics.get("sleep_stages", {})
            src = sm.get("label") if sm.get("available") else None
            why = None if sm.get("available") else sm.get("na_reason")
            if key == "sleep_interruptions" and src:
                src = f"Counted by this app from the {vendor} stage timeline"
        elif key in ("wear_min", "hours_pct"):
            src = ("Calculated by this app from gaps in continuous heart rate" if real else
                   "Wear within the sleep window (synthetic demo data)")
            if key == "hours_pct" and not hr_samples:
                why = "Needs continuous heart rate."
        has = card["days_with_data"] > 0
        if not has and why is None:
            if key.startswith("sleep_") and (m.get("available") or pd.metrics.get("sleep_stages", {}).get("available")):
                why = (f"{vendor} sent no sleep for these nights" +
                       (" (Polar AccessLink has not provided sleep for this account so far)." if real and dev["provider"] == "polar" else "."))
            elif all(r["status"] in ("missing", "outside") for r in this):
                why = "No data in this period (not worn or not synced)."
        today_missing = (real and key in DAILY_TOTALS and this and this[-1]["date"] == as_of.isoformat()
                         and this[-1].get(key) is None)
        card["source"] = src
        card["why_missing"] = why
        card["note"] = f"{vendor} sends today's total after the day ends." if today_missing else None
    if c.get("rhr_app"):
        dev_vals = [r["rhr_device"] for r in this if r["rhr_device"] is not None]
        c["rhr_app"]["device"] = {"label": pd.metrics.get("resting_hr", {}).get("label"),
                                  "available": pd.metrics.get("resting_hr", {}).get("available", False),
                                  "avg": round(sum(dev_vals) / len(dev_vals)) if dev_vals else None,
                                  "value": this[0]["rhr_device"] if n == 1 else None}

    t0 = datetime.combine(start, time(0), timezone.utc) - timedelta(days=1)
    wl = [w for w in (_workouts(conn, patient_id, t0) or [])
          if per["start"] <= local_date(datetime.fromisoformat(w["start"]), off).isoformat() <= per["end"]]
    audit("view_patient_summary", request, acct, patient_id=patient_id, group_id=p["group_id"],
          detail={"scope": per["scope"], "start": per["start"], "end": per["end"]})
    return {"period": per, "previous": None if prev is None else {"start": prev_start.isoformat(), "end": prev_end.isoformat()},
            "cards": c, "days": this, "workouts": wl, "workouts_known": workouts_known, "vendor": vendor, "real": real,
            "rules": "Totals add every day with a value. Daily averages use only days with enough wear (≥80 %). "
                     "Change compares daily averages with the previous period of the same length."}


def _main_sleep_ending(conn, patient_id, d: date, off) -> Optional[dict]:
    """The longest non-nap sleep that ended on local date d."""
    from ..ow_sync import local_midnight
    t0, t1 = local_midnight(d, off), local_midnight(d + timedelta(days=1), off)
    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == patient_id)
    r = conn.execute(select(db.event_record.c.id, db.event_record.c.start_datetime, db.event_record.c.end_datetime, db.sleep_details)
                     .join(db.sleep_details, db.sleep_details.c.record_id == db.event_record.c.id)
                     .where(db.event_record.c.data_source_id.in_(srcs), db.event_record.c.category == "sleep",
                            db.sleep_details.c.is_nap.is_(False), db.event_record.c.end_datetime >= t0, db.event_record.c.end_datetime < t1)
                     .order_by(db.sleep_details.c.sleep_total_duration_minutes.desc().nulls_last())).mappings().first()
    if not r:
        return None
    return {"record_id": r["id"], "start": r["start_datetime"].isoformat(), "end": r["end_datetime"].isoformat(),
            "minutes": r["sleep_total_duration_minutes"], "in_bed_minutes": r["sleep_time_in_bed_minutes"],
            "awake_minutes": r["sleep_awake_minutes"]}


def _night_details(conn, patient_id, night: dict, d: date, with_series: bool) -> dict:
    """Stage timeline + statistics, heart rate while in bed (lowest), and the night's breathing rate."""
    from ..ow_sync import _hr_times_values
    from ..sleep import load as load_stages, stats as stage_stats
    a, b = datetime.fromisoformat(night["start"]), datetime.fromisoformat(night["end"])
    tl = load_stages(conn, night["record_id"])
    st = stage_stats(tl, a) if tl else None
    hr = [(t, float(v)) for t, v in _hr_times_values(conn, patient_id, a, b)]
    asleep = [x for x in hr if not tl or any(s0 <= x[0] < s1 for s, s0, s1 in tl if s != "awake")]
    low = min(asleep, key=lambda x: x[1]) if asleep else None
    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == patient_id)
    rr = conn.execute(select(db.series_sample.c.value)
                      .join(db.series_type_definition, db.series_type_definition.c.id == db.series_sample.c.series_type_definition_id)
                      .where(db.series_sample.c.data_source_id.in_(srcs), db.series_type_definition.c.code == "respiratory_rate",
                             db.series_sample.c.recorded_at == datetime.combine(d, time(0), timezone.utc))).scalar()
    in_bed = night.get("in_bed_minutes") or round((b - a).total_seconds() / 60)
    out = {"stats": st, "in_bed_minutes": in_bed, "minutes": night.get("minutes"),
           "lowest_hr": None if not low else {"t": low[0].isoformat(), "bpm": round(low[1])},
           "breathing_rate": None if rr is None else round(float(rr), 1)}
    if with_series:
        out["timeline"] = [{"stage": s, "start": s0.isoformat(), "end": s1.isoformat()} for s, s0, s1 in tl]
        out["hr"] = [{"t": t.isoformat(), "bpm": v} for t, v in hr]
    return out
