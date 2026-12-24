"""SYNTHETIC day-by-day data feed for the demo patients (dev only; touches only ow.user.is_seed = true).

    python -m app.feed           # catch up: generate every missing day up to the patient's sync point
    python -m app.feed --loop    # catch up now, then re-check every FEED_INTERVAL_MINUTES (default 15)

Each fake patient's data starts on the day their device was connected (user_connection.created_at)
and grows one day at a time, like a real sync. Values are deterministic per (patient label, date),
so a day generated today or next week is identical.

Only metrics the capabilities table marks available for the patient's provider AND device model
are generated, in that provider's granularity (per cycle, per night, per day, spot tests), stored
the way Open Wearables normalizes them (see app/capability_data.py and tests/test_capabilities.py).
"""
import logging
import math
import os
import random
import sys
import time as _time
import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, insert, select, update

from . import db
from .capabilities import for_device
from .derive import as_of_date

log = logging.getLogger("wcs.feed")


# ----------------------------------------------------------------------------- per-patient profile
def profile(label: str, group_code: str, connected: date) -> dict:
    """Deterministic physiology + behaviour for one fake patient."""
    rng = random.Random(f"wcs-profile-{label}")
    k = int(label.split("-")[1]) - 1
    age = rng.randint(34, 76)
    p = {
        "age": age, "group": group_code, "k": k,
        "rhr": rng.uniform(52, 68) + (age - 50) * 0.05, "hrv": max(18, rng.uniform(30, 72) - (age - 45) * 0.45),
        "rr": rng.uniform(13.4, 16.4), "spo2": rng.uniform(95.2, 97.6), "skin": rng.uniform(33.3, 34.3),
        "sleep": rng.uniform(385, 450), "steps": rng.uniform(5000, 10000), "stress": rng.uniform(24, 42),
        # data-quality behaviour
        "sync_lag_days": 4 if (group_code, k) in {("CR", 2), ("LC", 4), ("SL", 1)} else 0,
        "miss_p": 0.25 if (group_code, k) in {("LC", 1), ("SL", 3)} else 0.05,
        "ecg_p": rng.uniform(0.08, 0.2), "spo2_test_p": rng.uniform(0.15, 0.35),
    }
    if group_code == "CR":
        p["steps"] = rng.uniform(3200, 5500)
    if group_code == "LC":
        p["steps"], p["hrv"], p["rhr"] = rng.uniform(2200, 4800), p["hrv"] * 0.8, p["rhr"] + 4
    if group_code == "SL":
        p["sleep"] = rng.uniform(315, 365)
    # Episodes and long gaps as day offsets from the connection date (fixed once connected)
    ep = []
    if group_code == "LC":
        ep += [(rng.randint(10, 85), rng.randint(2, 4), rng.uniform(0.6, 1.0)) for _ in range(rng.randint(1, 3))]
    elif rng.random() < 0.35:
        ep.append((rng.randint(20, 85), rng.randint(2, 4), rng.uniform(0.6, 1.0)))
    if k in (0, 3):
        ep.append((85, 3, 0.9))  # something happening around the time the demo was seeded
    p["episodes"] = ep
    p["gap"] = None
    if rng.random() < 0.4:
        g0 = rng.randint(5, 78)
        p["gap"] = (g0, g0 + rng.randint(3, 6))
    return p


def _day_rng(label, d, salt=""):
    return random.Random(f"wcs-day-{label}-{d.isoformat()}-{salt}")


def _hrv_ar(label, d):
    """Autocorrelated day-to-day HRV wobble, deterministic: decayed sum of the last 12 days' noise."""
    return sum((0.8 ** j) * _day_rng(label, d - timedelta(days=j), "hrv").gauss(0, 2.4) for j in range(12))


# ----------------------------------------------------------------------------- one day
def generate_day(label: str, p: dict, provider: str, caps: dict, ds_id, pid, d: date, i: int) -> dict:
    """Records for one day, or {} if the device recorded nothing that day."""
    rng = _day_rng(label, d)
    out = {"wear": [], "sleep": [], "series": [], "scores": []}
    if rng.random() < p["miss_p"] or (p["gap"] and p["gap"][0] <= i < p["gap"][1]):
        return {}
    have = {m for m, c in caps.items() if c["available"] and c["in_demo"]}

    ep = sum(sev * (1 - 0.25 * (i - s)) for s, ln, sev in p["episodes"] if s <= i < s + ln)
    weekend = d.weekday() >= 5
    t = min(i / 89, 1.0)
    coverage = 1.0 if rng.random() > 0.08 else rng.uniform(0.38, 0.79)
    scorable = coverage >= 0.6  # e.g. Whoop score_state UNSCORABLE, no Nightly Recharge

    g = p["group"]
    rhr = p["rhr"] + (-3.5 * t if g == "CR" else 0) + 7 * ep + rng.gauss(0, 1.3)
    hrv = max(8, p["hrv"] + (6 * t if g == "CR" else 0) + _hrv_ar(label, d) - 15 * ep + rng.gauss(0, 2.5))
    rr = p["rr"] + 1.4 * ep + rng.gauss(0, 0.25)
    spo2 = min(99.5, p["spo2"] - 1.6 * ep + rng.gauss(0, 0.5))
    skin_dev = 0.75 * ep + rng.gauss(0, 0.13)
    sleep_min = p["sleep"] + (55 * t if g == "SL" else 0) + 35 * ep - (30 if weekend else 0) + rng.gauss(0, 30)
    steps = max(300, p["steps"] * (1 + 0.7 * t if g == "CR" else 1) * (1 - 0.55 * min(ep, 1))
                * (1.15 if weekend else 1) * math.exp(rng.gauss(0, 0.28)))
    if g == "LC" and rng.random() < 0.08:
        steps *= 1.8

    wake = datetime.combine(d, time(6, 30), timezone.utc) + timedelta(minutes=rng.gauss(0, 35) + (50 if weekend else 0))
    asleep = sleep_min * (coverage + 0.12 if coverage < 0.8 else 1)
    awake_min = max(8, rng.gauss(38, 12) + 25 * ep)
    in_bed = asleep + awake_min
    start = wake - timedelta(minutes=in_bed)
    day_start = datetime.combine(d, time(0, 0), timezone.utc)
    out["wear"].append({"patient_id": pid, "date": d, "data_source_id": ds_id, "wear_minutes": round(in_bed * coverage),
                        "window_minutes": round(in_bed)})

    deep = asleep * rng.uniform(0.15, 0.22) * (0.85 if ep else 1)
    rem = asleep * rng.uniform(0.18, 0.25)
    light = asleep - deep - rem
    rec_id = uuid.uuid5(pid, f"sleep-{d}")
    out["sleep"].append((
        {"id": rec_id, "external_id": f"{provider}-sleep-{d:%Y%m%d}", "data_source_id": ds_id, "category": "sleep",
         "type": "sleep", "source_name": provider, "duration_seconds": round(in_bed * 60),
         "start_datetime": start, "end_datetime": wake, "zone_offset": "+00:00"},
        {"record_id": rec_id, "sleep_total_duration_minutes": round(asleep), "sleep_time_in_bed_minutes": round(in_bed),
         # only vendors that report it (Open Wearables derives it for others; we leave it empty)
         "sleep_efficiency_score": round(100 * asleep / in_bed, 2) if "sleep_efficiency" in have else None,
         "sleep_deep_minutes": round(deep), "sleep_rem_minutes": round(rem), "sleep_light_minutes": round(light),
         "sleep_awake_minutes": round(awake_min), "is_nap": False, "provider_state": "SCORED" if scorable else "UNSCORABLE"},
    ))

    def series(metric, code, value, at=wake, window=None):
        if metric in have and value is not None:
            out["series"].append({"data_source_id": ds_id, "series_type_definition_id": code, "recorded_at": at,
                                  "zone_offset": "+00:00", "window_seconds": window, "value": round(value, 3)})

    def score(cat, value, components, at=wake):
        if value is not None:
            out["scores"].append({"id": uuid.uuid5(pid, f"{cat}-{d}"), "user_id": pid, "data_source_id": ds_id,
                                  "provider": provider, "category": cat, "value": round(value, 3), "recorded_at": at,
                                  "zone_offset": "+00:00", "components": components})

    z_hrv = (hrv - p["hrv"]) / max(p["hrv"] * 0.18, 4)
    sleep_perf = max(20, min(100, 100 * asleep / max(p["sleep"] + 20, 1) + rng.gauss(0, 4)))

    if provider == "whoop":
        if scorable:
            series("resting_hr", "resting_heart_rate", rhr)
            series("hrv", "heart_rate_variability_rmssd", hrv)
            series("spo2", "oxygen_saturation", spo2)
            series("skin_temp", "skin_temperature", p["skin"] + skin_dev)
            if "recovery" in have:
                score("recovery", max(1, min(99, 62 + 22 * z_hrv - 2.5 * (rhr - p["rhr"]) + rng.gauss(0, 5))),
                      {"user_calibrating": i < 4})
            if "sleep_score" in have:
                comps = {"sleep_consistency_percentage": round(rng.uniform(55, 90))}
                if "respiratory_rate" in have:
                    comps["respiratory_rate"] = round(rr, 2)
                if "sleep_efficiency" in have:
                    comps["sleep_efficiency_percentage"] = round(100 * asleep / in_bed, 1)
                score("sleep", sleep_perf, comps)
        if "strain" in have:
            comps = {"kilojoule": round(7000 + steps * 0.35 + rng.gauss(0, 400))}
            if "day_avg_hr" in have:
                comps["average_heart_rate"] = round(rhr + 14 + steps / 1500 + rng.gauss(0, 2))
            if "day_max_hr" in have:
                comps["max_heart_rate"] = round(rhr + 70 + steps / 400 + rng.gauss(0, 8))
            score("strain", max(2, min(21, 4 + 9 * steps / 10000 + rng.gauss(0, 1.5))), comps, at=day_start)
        series("steps", "steps", steps if coverage >= 0.95 else None, day_start, 86400)  # null unless worn all cycle

    elif provider == "polar":
        if scorable:
            series("hrv", "heart_rate_variability_rmssd", hrv * 0.85, window=14400)
            series("respiratory_rate", "respiratory_rate", rr + 0.3, window=14400)
            if "recovery" in have:
                ans = max(-10, min(10, 3 * z_hrv - 0.6 * (rhr - p["rhr"]) + rng.gauss(0, 1.2)))
                status = 1 + round((ans + 10) / 20 * 5)
                comps = {"ans_charge": round(ans, 1), "beat_to_beat_avg": round(60000 / (rhr + 2.5))}
                if "resting_hr" in have:
                    comps["heart_rate_avg"] = round(rhr + 2.5)  # overnight average reads above resting HR
                score("recovery", status, comps)
            series("skin_temp", "skin_temperature", p["skin"] + skin_dev)
            series("skin_temp_dev", "skin_temperature_deviation", skin_dev)
        if "sleep_score" in have:
            score("sleep", max(1, min(100, sleep_perf * 0.9 + 5)), {"continuity": round(rng.uniform(2.5, 4.5), 1)})
        series("steps", "steps", steps, day_start, 86400)
        series("active_energy", "active_energy", steps * rng.uniform(0.035, 0.045) + rng.gauss(60, 20), day_start, 86400)
        series("active_minutes", "active_time", steps / rng.uniform(95, 120), day_start, 86400)
        if "strain" in have:
            score("strain", max(5, 12 + 45 * steps / 10000 + rng.gauss(0, 6)), {"tolerance": round(rng.uniform(20, 60), 1)},
                  at=day_start)
        # on-demand spot tests (only on models with the sensors)
        test_at = day_start + timedelta(hours=rng.uniform(9, 20))
        if rng.random() < p["spo2_test_p"]:
            series("spo2", "oxygen_saturation", spo2 + rng.gauss(0, 0.6), test_at, 60)
        if rng.random() < p["ecg_p"]:
            series("ecg_hrv", "heart_rate_variability_rmssd", hrv * 1.1 + rng.gauss(0, 5), test_at + timedelta(minutes=5), 30)
            series("ecg_avg_hr", "heart_rate", rhr + 12 + rng.gauss(0, 4), test_at + timedelta(minutes=5), 30)

    else:  # garmin
        series("resting_hr", "resting_heart_rate", rhr - 0.5, day_start, 86400)
        if scorable:
            series("hrv", "heart_rate_variability_rmssd", hrv * 0.95)
            series("skin_temp_dev", "skin_temperature_deviation", skin_dev)
        series("spo2", "oxygen_saturation", spo2 - 0.6, day_start, 86400)
        series("respiratory_rate", "respiratory_rate", rr + 1.5 + rng.gauss(0, 0.4), day_start, 86400)  # waking
        if "recovery" in have:
            score("body_battery", max(5, min(100, 70 + 14 * z_hrv - 25 * ep + rng.gauss(0, 7))), {}, at=day_start)
        if "stress" in have:
            score("stress", max(5, min(95, p["stress"] + 14 * ep + rng.gauss(0, 4))), {"stressQualifier": "balanced"},
                  at=day_start)
        if "sleep_score" in have:
            score("sleep", max(1, min(100, sleep_perf * 0.95)), {"qualifier": "FAIR"})
        series("steps", "steps", steps, day_start, 86400)
        series("active_energy", "active_energy", steps * rng.uniform(0.04, 0.05) + rng.gauss(40, 15), day_start, 86400)
        series("active_minutes", "active_time", max(0, steps / 220 + rng.gauss(0, 6)), day_start, 86400)
    return out


# ----------------------------------------------------------------------------- catch-up for all fake patients
def catch_up(as_of: date = None) -> int:
    as_of = as_of or as_of_date()
    days_written = 0
    with db.engine.begin() as conn:
        type_id = {c: i for c, i in conn.execute(select(db.series_type_definition.c.code, db.series_type_definition.c.id))}
        rows = conn.execute(
            select(db.patient.c.id, db.patient.c.label, db.ow_user.c.is_seed, db.data_source.c.id.label("ds_id"),
                   db.data_source.c.provider, db.data_source.c.device_model, db.user_connection.c.id.label("conn_id"),
                   db.user_connection.c.created_at)
            .join(db.ow_user, db.ow_user.c.id == db.patient.c.id)
            .join(db.data_source, db.data_source.c.user_id == db.patient.c.id)
            .join(db.user_connection, db.user_connection.c.id == db.data_source.c.user_connection_id)
            .where(db.ow_user.c.is_seed.is_(True))
        ).mappings().all()
        for r in rows:
            connected = r["created_at"].astimezone(timezone.utc).date()
            p = profile(r["label"], r["label"].split("-")[0], connected)
            caps = for_device(conn, r["provider"], r["device_model"])
            last_gen = conn.execute(select(func.max(db.daily_wear.c.date)).where(db.daily_wear.c.patient_id == r["id"])).scalar()
            # the device has synced up to (as_of - lag); days before that are final
            sync_through = as_of - timedelta(days=p["sync_lag_days"])
            d = max(connected, (last_gen + timedelta(days=1)) if last_gen else connected)
            # resume after the last day we already considered (also days that recorded nothing)
            marker = conn.execute(select(db.user_connection.c.last_synced_at).where(db.user_connection.c.id == r["conn_id"])).scalar()
            if marker:
                d = max(d, marker.astimezone(timezone.utc).date())
            batch = {"wear": [], "sleep": [], "series": [], "scores": []}
            while d <= sync_through:
                recs = generate_day(r["label"], p, r["provider"], caps, r["ds_id"], r["id"], d, (d - connected).days)
                for k, v in recs.items():
                    batch[k].extend(v)
                d += timedelta(days=1)
                days_written += 1
            for s in batch["series"]:
                s["series_type_definition_id"] = type_id[s["series_type_definition_id"]]
            if batch["wear"]:
                conn.execute(insert(db.daily_wear), batch["wear"])
            if batch["sleep"]:
                conn.execute(insert(db.event_record), [x[0] for x in batch["sleep"]])
                conn.execute(insert(db.sleep_details), [x[1] for x in batch["sleep"]])
                from .sleep import backfill_demo
                backfill_demo(conn)   # synthetic stage timeline for the new demo nights
            if batch["series"]:
                conn.execute(insert(db.series_sample), batch["series"])
            if batch["scores"]:
                conn.execute(insert(db.health_score), batch["scores"])
            # last_synced_at = the morning after the last synced day (so the next run resumes at sync_through + 1)
            conn.execute(update(db.user_connection).where(db.user_connection.c.id == r["conn_id"]).values(
                last_synced_at=datetime.combine(sync_through + timedelta(days=1), time(7, 5), timezone.utc)))
    return days_written


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    from .migrate import assert_at_head
    assert_at_head()
    log.info("Fake feed: generated %d patient-days.", catch_up())
    if "--loop" in sys.argv:
        # Short, frequent checks instead of one long sleep until a set time: a long sleep stalls when the
        # host (e.g. a laptop running Docker Desktop) is suspended. catch_up() is idempotent, so checking
        # often is cheap and fills in any days missed while the machine was off.
        every = int(os.environ.get("FEED_INTERVAL_MINUTES", "15")) * 60
        while True:
            _time.sleep(every)
            n = catch_up()
            if n:
                log.info("Fake feed: generated %d patient-days.", n)
