"""Open Wearables -> this app: users, connection status, and the data pull.

Flow for a patient
  1. Added by a clinician      -> an OW user is created; its id is stored in patient.open_wearables_user_id.
  2. "Invite patient to connect" -> OW mints a connect token; the clinician gets a link (copy / QR) to a
     public page of this app; status becomes "pending". The clinician never signs in to the vendor.
     The patient opens the link on their own device and signs in to their own vendor account.
  3. Status is never assumed: check_connection() asks OW (GET /connections) and only an *active*
     OW connection makes the patient "connected". Then a first sync job is queued.
  4. A sync job (queued by "Sync now", by step 3, or every OW_SYNC_INTERVAL_HOURS by the worker)
     asks OW to pull from the vendor, waits for OW's run to finish, then copies the patient's data
     from OW into the ow.* tables this app reads, and infers wear time from continuous-HR gaps.

Run the worker with:  python -m app.ow_sync --loop
"""
import hashlib
import logging
import secrets
import sys
import time as _time
import uuid
from datetime import date, datetime, time, timedelta, timezone
from statistics import median
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import and_, delete, func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from . import config, db
from .ow_client import OWError, client

log = logging.getLogger("wcs.ow_sync")
NS = uuid.UUID("6f1c7d5e-7d0a-4f43-9a55-0a4c1f3b9e21")  # namespace for ids derived from OW ids

OW_PROVIDER = {"whoop": "whoop", "polar": "polar", "garmin": "garmin", "oura": "oura"}  # file_import: no OAuth
# Series pulled from OW. Continuous/nightly series are stored per sample; daily activity comes from summaries.
SERIES_PULLED = ["heart_rate", "heart_rate_variability_rmssd", "respiratory_rate", "oxygen_saturation",
                 "skin_temperature", "skin_temperature_deviation"]
# Daily activity: OW's daily summary when it has one; otherwise the day's sum of OW's per-minute samples.
ACTIVITY = {"steps": "steps", "active_energy": "active_energy", "active_time": "active_time"}
NIGHTLY = {"heart_rate_variability_rmssd", "respiratory_rate"}  # one value per night (see nightly_values)
NIGHT_COMPONENT = {"heart_rate_variability_rmssd": "heart_rate_variability_avg", "respiratory_rate": "breathing_rate_avg"}
NIGHT_WINDOW = timedelta(hours=4)   # Polar computes Nightly Recharge over roughly the first 4 hours of sleep


def nightly_values(samples: Dict[str, List[Tuple[datetime, float]]], sleeps: List[dict], scores: List[dict],
                   off: timedelta) -> Dict[Tuple[date, str], Tuple[float, str]]:
    """One HRV and one breathing value per night, keyed by the local wake-up date, with its origin:
    the device's own nightly average (Nightly Recharge component) when Open Wearables has it, else the
    mean of the device's 5-minute values over the first 4 hours of that sleep (calculated by this app)."""
    out: Dict[Tuple[date, str], Tuple[float, str]] = {}
    for sl in sleeps:
        if sl.get("is_nap"):
            continue
        a, b = _dt(sl["start_time"]), _dt(sl["end_time"])
        d = local_date(b, off)
        for code, vals in samples.items():
            w = [v for t, v in vals if a <= t < min(b, a + NIGHT_WINDOW)]
            if w:
                out[(d, code)] = (round(sum(w) / len(w), 1), "app:mean_5min_first4h_of_sleep:v1")
    for h in scores:
        if str(h.get("category")) != "recovery":
            continue
        d = _dt(h["recorded_at"]).date()   # Polar dates Nightly Recharge by the morning it ends
        comps = h.get("components") or {}
        for code, key in NIGHT_COMPONENT.items():
            v = comps.get(key)
            v = v.get("value") if isinstance(v, dict) else v
            if v is not None:
                out[(d, code)] = (float(v), f"device:nightly_recharge:{key}")
    return out
DAY = 86400
RUNNING_STATES = {"queued", "pending", "running", "in_progress", "started", "progress", "processing"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(s) -> Optional[datetime]:
    if s is None or isinstance(s, datetime):
        return s
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse_offset(z) -> Optional[timedelta]:
    """'+02:00' -> timedelta(hours=2); None for anything else."""
    try:
        sign = -1 if str(z)[0] == "-" else 1
        h, m = str(z).lstrip("+-").split(":")[:2]
        return sign * timedelta(hours=int(h), minutes=int(m))
    except (ValueError, IndexError, TypeError):
        return None


def fmt_offset(off: timedelta) -> str:
    mins = int(off.total_seconds() // 60)
    return f"{'-' if mins < 0 else '+'}{abs(mins) // 60:02d}:{abs(mins) % 60:02d}"


def patient_offset(conn, pid, recent: Iterable[dict] = ()) -> timedelta:
    """The patient's UTC offset: from the newest record carrying one (this pull first), else stored
    records, else DEFAULT_UTC_OFFSET."""
    for r in sorted(recent, key=lambda r: str(r.get("start_time") or ""), reverse=True):
        off = parse_offset(r.get("zone_offset"))
        if off is not None:
            return off
    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == pid)
    z = conn.execute(select(db.event_record.c.zone_offset).where(db.event_record.c.data_source_id.in_(srcs),
                                                                 db.event_record.c.zone_offset.is_not(None))
                     .order_by(db.event_record.c.start_datetime.desc()).limit(1)).scalar()
    if z is None:
        z = conn.execute(select(db.series_sample.c.zone_offset).where(db.series_sample.c.data_source_id.in_(srcs),
                                                                      db.series_sample.c.zone_offset.is_not(None))
                         .order_by(db.series_sample.c.recorded_at.desc()).limit(1)).scalar()
    return parse_offset(z) if parse_offset(z) is not None else (parse_offset(config.DEFAULT_UTC_OFFSET) or timedelta(0))


def local_date(at: datetime, off: timedelta) -> date:
    return (at.astimezone(timezone.utc) + off).date()


def local_midnight(d: date, off: timedelta) -> datetime:
    return datetime.combine(d, time(0), timezone(off)).astimezone(timezone.utc)


def _did(*parts) -> uuid.UUID:
    return uuid.uuid5(NS, ":".join(str(p) for p in parts))


APP_SOURCES = {"polar flow app", "polar flow", "garmin connect", "whoop app"}  # apps, not devices


def normalise_model(provider: str, raw: Optional[str]) -> Optional[str]:
    """Map OW's device string to the model names used in the capability table. App names are not devices."""
    if not raw or raw.strip().lower() in APP_SOURCES:
        return None
    r = raw.lower()
    known = {"loop": "Polar Loop", "vantage v3": "Polar Vantage V3", "pacer pro": "Polar Pacer Pro",
             "whoop 4": "Whoop 4.0", "venu 3": "Garmin Venu 3"}
    for k, v in known.items():
        if k in r:
            return v
    return raw[:100]


# =============================================================================================== users
def ensure_ow_user(conn, patient: dict, ow=None) -> str:
    """The patient's OW user id, creating the OW user if needed. Raises OWError."""
    if patient.get("open_wearables_user_id"):
        return patient["open_wearables_user_id"]
    ow = ow or client()
    u = ow.create_user(external_user_id=str(patient["id"]))  # our internal UUID: no names, no study code
    conn.execute(update(db.patient).where(db.patient.c.id == patient["id"]).values(open_wearables_user_id=u["id"]))
    patient["open_wearables_user_id"] = u["id"]
    log.info("Created Open Wearables user for patient %s.", patient["id"])
    return u["id"]


# ========================================================================================= connection
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_invite(conn, patient: dict, account_id: Optional[int], base_url: str) -> Tuple[str, dict]:
    """New invite link for the patient's own sign-in; revokes earlier links. Returns (link, invite row)."""
    provider = OW_PROVIDER.get(patient["device_provider"])
    if not provider:
        raise ValueError("File import has no device sign-in.")
    ow = client()
    uid = ensure_ow_user(conn, patient, ow)
    ct = ow.mint_connect_token(uid)
    token = secrets.token_urlsafe(32)
    t = now()
    conn.execute(update(db.connection_invite).where(db.connection_invite.c.patient_id == patient["id"],
                                                    db.connection_invite.c.revoked_at.is_(None),
                                                    db.connection_invite.c.connected_at.is_(None)).values(revoked_at=t))
    inv = conn.execute(insert(db.connection_invite).values(
        patient_id=patient["id"], provider=provider, token_hash=_hash(token), ow_connect_token=ct["token"],
        created_by=account_id, created_at=t, expires_at=_dt(ct["expires_at"])).returning(*db.connection_invite.c)).mappings().one()
    if patient["connection_status"] != "connected":
        conn.execute(update(db.patient).where(db.patient.c.id == patient["id"]).values(
            connection_status="pending", connection_checked_at=t, connection_message=None))
        patient.update(connection_status="pending", connection_message=None)
    return f"{base_url.rstrip('/')}/connect/{token}", dict(inv)


def invite_state(inv: Optional[dict], at: Optional[datetime] = None) -> Optional[str]:
    if not inv:
        return None
    at = at or now()
    if inv.get("connected_at"):
        return "connected"
    if inv.get("revoked_at"):
        return "replaced"
    if inv["expires_at"] <= at:
        return "expired"
    return "opened" if inv.get("opened_at") else "sent"


def latest_invite(conn, pid) -> Optional[dict]:
    r = conn.execute(select(db.connection_invite).where(db.connection_invite.c.patient_id == pid)
                     .order_by(db.connection_invite.c.id.desc())).mappings().first()
    return dict(r) if r else None


def invite_view(inv: Optional[dict]) -> Optional[dict]:
    if not inv:
        return None
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"state": invite_state(inv), "provider": inv["provider"], "sent_at": iso(inv["created_at"]),
            "expires_at": iso(inv["expires_at"]), "opened_at": iso(inv.get("opened_at")),
            "connected_at": iso(inv.get("connected_at"))}


def invite_by_token(conn, token: str) -> Optional[dict]:
    if not token or len(token) > 100:
        return None
    r = conn.execute(select(db.connection_invite).where(db.connection_invite.c.token_hash == _hash(token))).mappings().first()
    return dict(r) if r else None


def patient_signin_url(conn, inv: dict) -> str:
    """The vendor sign-in for the patient's own account, started with the invite's connect token."""
    p = conn.execute(select(db.patient).where(db.patient.c.id == inv["patient_id"])).mappings().one()
    uid = p["open_wearables_user_id"]
    done = f"{config.OPEN_WEARABLES_FRONTEND_URL}/users/{uid}/pair/success?provider={inv['provider']}"
    url = client().authorization_url_for_patient(inv["provider"], uid, inv["ow_connect_token"], done)
    t = now()
    conn.execute(update(db.connection_invite).where(db.connection_invite.c.id == inv["id"]).values(opened_at=t))
    # Ask Open Wearables often for the next hour (see check_pending).
    conn.execute(update(db.patient).where(db.patient.c.id == p["id"], db.patient.c.connection_status != "connected")
                 .values(connection_status="pending", connection_checked_at=t))
    return url


def check_connection(conn, patient: dict) -> dict:
    """Ask OW for the real connection state and store it. Never infers 'connected' locally."""
    pid, provider = patient["id"], OW_PROVIDER.get(patient["device_provider"])
    uid = patient.get("open_wearables_user_id")
    if not uid or not provider:
        return {"connection_status": patient["connection_status"], "message": patient.get("connection_message")}
    conns = [c for c in client().connections(uid) if c.get("provider") == provider]
    active = next((c for c in conns if c.get("status") == "active"), None)
    before = patient["connection_status"]
    if active:
        status, msg = "connected", None
        _upsert_connection(conn, pid, provider, active)
    elif conns:
        st = conns[0].get("status")
        status, msg = "error", f"{provider.title()} access is {st} in Open Wearables. Connect the device again."
        conn.execute(update(db.user_connection).where(db.user_connection.c.user_id == pid).values(status=st))
    else:
        status = "pending" if before == "pending" else ("error" if before == "connected" else "not_connected")
        msg = ("The connection is no longer listed in Open Wearables. Connect the device again."
               if before == "connected" else None)
    conn.execute(update(db.patient).where(db.patient.c.id == pid).values(
        connection_status=status, connection_checked_at=now(), connection_message=msg))
    if status == "connected":
        conn.execute(update(db.connection_invite).where(db.connection_invite.c.patient_id == pid,
                                                        db.connection_invite.c.revoked_at.is_(None),
                                                        db.connection_invite.c.connected_at.is_(None)).values(connected_at=now()))
    if status == "connected" and before != "connected":
        enqueue(conn, pid, "connected")
        log.info("Patient %s is now connected to %s; first sync queued.", pid, provider)
    patient.update(connection_status=status, connection_message=msg)
    return {"connection_status": status, "message": msg}


def _upsert_connection(conn, pid, provider, c: dict) -> uuid.UUID:
    cid = uuid.UUID(str(c["id"]))
    stmt = pg_insert(db.user_connection).values(id=cid, user_id=pid, provider=provider, status="active",
                                                created_at=_dt(c.get("created_at")) or now())
    conn.execute(stmt.on_conflict_do_update(index_elements=["id"], set_={"status": "active"}))
    return cid


# ================================================================================================ jobs
def enqueue(conn, pid, trigger: str, requested_by: Optional[int] = None) -> dict:
    """Queue a pull unless one is already queued or running for this patient."""
    conn.execute(text("SELECT pg_advisory_xact_lock(727200, hashtext(:p))"), {"p": str(pid)})
    j = conn.execute(select(db.ow_sync_job).where(db.ow_sync_job.c.patient_id == pid,
                                                  db.ow_sync_job.c.status.in_(["queued", "running"]))
                     .order_by(db.ow_sync_job.c.id.desc())).mappings().first()
    if j:
        return dict(j)
    jid = conn.execute(insert(db.ow_sync_job).values(patient_id=pid, trigger=trigger, requested_by=requested_by,
                                                     stage="Waiting for the sync worker").returning(db.ow_sync_job.c.id)).scalar()
    return dict(conn.execute(select(db.ow_sync_job).where(db.ow_sync_job.c.id == jid)).mappings().one())


def job_view(j) -> Optional[dict]:
    if not j:
        return None
    j = dict(j)
    for k in ("created_at", "started_at", "finished_at", "window_start", "window_end"):
        j[k] = j[k].isoformat() if j.get(k) else None
    j["patient_id"] = str(j["patient_id"])
    return j


def _set(jid, **values):
    with db.engine.begin() as c:
        c.execute(update(db.ow_sync_job).where(db.ow_sync_job.c.id == jid).values(**values))


def claim_next() -> Optional[int]:
    with db.engine.begin() as c:
        jid = c.execute(text(
            "SELECT id FROM app.ow_sync_job WHERE status = 'queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1")).scalar()
        if jid:
            c.execute(update(db.ow_sync_job).where(db.ow_sync_job.c.id == jid).values(
                status="running", started_at=now(), stage="Starting"))
        return jid


def run_job(jid: int, ow=None, wait_seconds: Optional[int] = None) -> dict:
    """Run one sync job to completion. Errors are stored on the job, never raised."""
    ow = ow or client()
    wait_seconds = config.OW_WAIT_FOR_PROVIDER_SECONDS if wait_seconds is None else wait_seconds
    with db.engine.connect() as c:
        job = c.execute(select(db.ow_sync_job).where(db.ow_sync_job.c.id == jid)).mappings().one()
        p = c.execute(select(db.patient).where(db.patient.c.id == job["patient_id"])).mappings().one()
        prev_end = c.execute(select(func.max(db.ow_sync_job.c.window_end)).where(
            db.ow_sync_job.c.patient_id == p["id"], db.ow_sync_job.c.status == "done")).scalar()
    provider = OW_PROVIDER.get(p["device_provider"])
    uid = p["open_wearables_user_id"]
    try:
        if not uid or not provider or p["connection_status"] != "connected":
            raise OWError("The patient's device is not connected in Open Wearables.")
        # 1. Ask OW to fetch from the vendor (OW itself talks to Polar etc.), then wait for its run.
        asked_at = now()
        _set(jid, stage=f"Open Wearables is fetching from {provider.title()}")
        ow_note = None
        try:
            runs_before = ow.sync_runs(uid)
            requested = True
            if job["trigger"] == "connected" and not any(r.get("provider") == provider for r in runs_before):
                ow.request_historical_sync(provider, uid, config.OW_HISTORY_DAYS)
            elif job["trigger"] != "connected":
                ow.request_sync(provider, uid)
            else:
                requested = False  # OW already started its own history pull on connect: just wait for it
            ow_note = _wait_for_ow(ow, uid, provider, asked_at, wait_seconds, requested)
        except OWError as e:
            if e.kind in ("unreachable", "auth", "not_configured", "timeout"):
                raise
            ow_note = f"Open Wearables could not start a new pull ({e.message}); copied what it already had."
        # 2. Copy from OW into this app's tables.
        end = now()
        start = end - timedelta(days=config.OW_HISTORY_DAYS) if not prev_end else prev_end - timedelta(days=3)
        _set(jid, stage="Copying data from Open Wearables", window_start=start, window_end=end)
        counts = pull(p, start, end, ow)
        if ow_note:
            counts["note"] = ow_note
        _set(jid, status="done", finished_at=now(), stage="Done", counts=counts)
        log.info("Sync job %s done: %s", jid, {k: v for k, v in counts.items() if k != "note"})
    except OWError as e:
        _set(jid, status="error", finished_at=now(), stage="Failed", error=e.message)
        log.warning("Sync job %s failed: %s", jid, e.message)
    except Exception:  # noqa: BLE001 - record and keep the worker alive
        log.exception("Sync job %s crashed", jid)
        _set(jid, status="error", finished_at=now(), stage="Failed", error="Unexpected error while syncing (see server log).")
    with db.engine.connect() as c:
        return dict(c.execute(select(db.ow_sync_job).where(db.ow_sync_job.c.id == jid)).mappings().one())


def _running(r) -> bool:
    return str(r.get("status", "")).lower() in RUNNING_STATES


def _wait_for_ow(ow, uid, provider, asked_at, wait_seconds, requested: bool = True) -> Optional[str]:
    """Wait until OW's pull from the vendor is over. With requested=False no new run is expected:
    only wait while one is still running."""
    deadline = _time.monotonic() + wait_seconds
    seen = False
    while True:
        runs = [r for r in ow.sync_runs(uid) if r.get("provider") == provider]
        if not requested:
            mine = [r for r in runs if _running(r)] or [max(runs, key=lambda r: str(r.get("last_update") or ""))] if runs else []
        else:
            mine = [r for r in runs if _running(r) or
                    (_dt(r.get("started_at") or r.get("last_update")) or asked_at) >= asked_at - timedelta(seconds=10)]
        if mine:
            seen = True
            if not any(_running(r) for r in mine):
                failed = [r for r in mine if str(r.get("status", "")).lower() in ("failed", "error")]
                if failed:
                    return f"Open Wearables' pull from {provider.title()} reported: {failed[0].get('error') or failed[0].get('message') or 'failed'}."
                return None
        if _time.monotonic() >= deadline:
            return (f"Open Wearables was still fetching from {provider.title()} after {wait_seconds} s; "
                    "copied what it had so far. Sync again later for the rest." if seen else
                    f"No Open Wearables run for {provider.title()} was seen within {wait_seconds} s; copied what it already had.")
        _time.sleep(3)


# ================================================================================================ pull
def pull(p: dict, start: datetime, end: datetime, ow=None) -> dict:
    """Copy one patient's OW data in [start, end] into the ow.* tables, then recompute wear."""
    ow = ow or client()
    pid, uid, provider = p["id"], p["open_wearables_user_id"], OW_PROVIDER[p["device_provider"]]
    sources = ow.data_sources(uid)
    connections = [c for c in ow.connections(uid) if c.get("provider") == provider]
    sleeps = ow.sleep_sessions(uid, start, end, provider=provider)
    workouts = ow.workouts(uid, start, end, provider=provider)
    with db.engine.connect() as c:
        off = patient_offset(c, pid, list(workouts) + list(sleeps))
    # Open Wearables stores Polar's local clock times (continuous HR, per-minute steps) as UTC, so the
    # newest hours look like future times: ask up to now + offset, then shift them back below.
    fix = off if provider == "polar" and config.OW_POLAR_LOCAL_TIME_FIX else timedelta(0)
    series = ow.timeseries(uid, start, end + max(fix, timedelta(0)), SERIES_PULLED + list(ACTIVITY), provider=provider)
    activity = ow.activity_summaries(uid, start, end)
    scores = ow.health_scores(uid, start, end, provider=provider)
    counts = {"samples": 0, "heart_rate_samples": 0, "nightly_values": 0, "daily_activity_values": 0,
              "sleep_sessions": 0, "workouts": 0, "scores": 0, "wear_days": 0}

    with db.engine.begin() as conn:
        type_id = {c: i for c, i in conn.execute(select(db.series_type_definition.c.code, db.series_type_definition.c.id))}
        if fix:
            counts["polar_time_fix"] = fmt_offset(off)
        conn_id = _upsert_connection(conn, pid, provider, connections[0]) if connections else \
            conn.execute(select(db.user_connection.c.id).where(db.user_connection.c.user_id == pid)).scalar()
        src_for = _sync_sources(conn, pid, provider, conn_id, sources)

        # --- continuous and nightly series (upsert; window replaced for nightly per-night values)
        rows = []
        night_samples: Dict[str, List[Tuple[datetime, float]]] = {}
        intraday: Dict[Tuple[date, str], float] = {}
        for s in series:
            code, at = s.get("type"), _dt(s.get("timestamp"))
            zone = s.get("zone_offset")
            # Only Polar's continuous series (no device in their source) carry the local-time bug; heart rate that
            # Open Wearables takes from the sleep record ("Polar Loop Gen 2" as device) is already true UTC.
            if at is not None and fix and not zone and not s.get("period_end") and code in ("heart_rate", *ACTIVITY) \
                    and not (s.get("window_seconds") or 0) >= 3600 and not (s.get("source") or {}).get("device"):
                at, zone = at - fix, fmt_offset(off)
            if code in ACTIVITY:  # summed per local day below, only where OW's daily summary has no value
                if at is not None and s.get("value") is not None and not s.get("is_daily_total"):
                    k = (local_date(at, off), ACTIVITY[code])
                    intraday[k] = intraday.get(k, 0.0) + float(s["value"])
                continue
            if code not in type_id or at is None or s.get("value") is None:
                continue
            window = s.get("window_seconds")
            if code in NIGHTLY:
                # A value Open Wearables marks as the night's average is used as is; 5-minute values inside
                # the night are collected and averaged per night below (nightly_values).
                if not (s.get("period_end") or (window and window >= 3600)):
                    night_samples.setdefault(code, []).append((at, float(s["value"])))
                    continue
                window = DAY
                counts["nightly_values"] += 1
            elif code == "heart_rate":
                window = None  # continuous series, not a spot test
                counts["heart_rate_samples"] += 1
            rows.append({"external_id": None, "data_source_id": src_for(s.get("source")), "series_type_definition_id": type_id[code],
                         "recorded_at": at, "zone_offset": zone if code == "heart_rate" else s.get("zone_offset"),
                         "window_seconds": window, "value": s["value"]})
        # Continuous HR: replace what this pull covers (earlier copies may carry uncorrected Polar times).
        my_srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == pid)
        conn.execute(delete(db.series_sample).where(
            db.series_sample.c.data_source_id.in_(my_srcs), db.series_sample.c.series_type_definition_id == type_id["heart_rate"],
            db.series_sample.c.window_seconds.is_(None),
            db.series_sample.c.recorded_at >= start - fix, db.series_sample.c.recorded_at <= end))
        counts["samples"] += _upsert_samples(conn, rows)

        # --- one HRV / breathing value per night (device average, else this app's mean of the 5-min values)
        have_daily = {(r["recorded_at"].date(), code) for r in rows for code, tid in type_id.items()
                      if code in NIGHTLY and r["series_type_definition_id"] == tid and r["window_seconds"] == DAY}
        rows = []
        for (d, code), (v, origin) in nightly_values(night_samples, sleeps, scores, off).items():
            if (d, code) in have_daily or code not in type_id:
                continue
            rows.append({"external_id": origin, "data_source_id": src_for(None), "series_type_definition_id": type_id[code],
                         "recorded_at": datetime.combine(d, time(0), timezone.utc), "zone_offset": fmt_offset(off),
                         "window_seconds": DAY, "value": v})
            counts["nightly_values"] += 1
        counts["samples"] += _upsert_samples(conn, rows)

        # --- daily activity: one value per day from OW's daily summary
        rows = []
        from_summary = set()
        for a in activity:
            prov = ((a.get("source") or {}).get("provider"))
            if prov and prov != provider:
                continue
            d = date.fromisoformat(str(a["date"])[:10])
            at = datetime.combine(d, time(0), timezone.utc)
            for field, code in (("steps", "steps"), ("active_calories_kcal", "active_energy"), ("active_minutes", "active_time"),
                                ("distance_meters", "distance_walking_running"), ("total_calories_kcal", "total_energy")):
                if a.get(field) is not None and code in type_id:
                    rows.append({"external_id": None, "data_source_id": src_for(a.get("source")), "series_type_definition_id": type_id[code],
                                 "recorded_at": at, "zone_offset": None, "window_seconds": DAY, "value": a[field]})
                    from_summary.add((d, code))
                    counts["daily_activity_values"] += 1
        default_src = src_for(None)
        for (d, code), total in sorted(intraday.items()):
            if (d, code) in from_summary or code not in type_id:
                continue
            rows.append({"external_id": "sum_of_ow_samples", "data_source_id": default_src, "series_type_definition_id": type_id[code],
                         "recorded_at": datetime.combine(d, time(0), timezone.utc), "zone_offset": None,
                         "window_seconds": DAY, "value": round(total, 1)})
            counts["daily_activity_values"] += 1
        counts["samples"] += _upsert_samples(conn, rows)

        # --- events and scores: replace what this window held, so a session OW re-keyed is not duplicated
        my_sources = select(db.data_source.c.id).where(db.data_source.c.user_id == pid)
        conn.execute(delete(db.event_record).where(db.event_record.c.data_source_id.in_(my_sources),
                                                   db.event_record.c.category.in_(["sleep", "workout"]),
                                                   db.event_record.c.start_datetime >= start,
                                                   db.event_record.c.start_datetime <= end))
        conn.execute(delete(db.health_score).where(db.health_score.c.user_id == pid,
                                                   db.health_score.c.recorded_at >= start,
                                                   db.health_score.c.recorded_at <= end))
        for s in sleeps:
            rid = _did("sleep", s["id"])
            st, en = _dt(s["start_time"]), _dt(s["end_time"])
            conn.execute(pg_insert(db.event_record).values(
                id=rid, external_id=str(s["id"]), data_source_id=src_for(s.get("source")), category="sleep", type="sleep",
                source_name=(s.get("source") or {}).get("provider"), duration_seconds=s.get("duration_seconds"),
                start_datetime=st, end_datetime=en, zone_offset=s.get("zone_offset")).on_conflict_do_nothing())
            stg = s.get("stages") or {}
            secs = s.get("sleep_duration_seconds")
            from .sleep import store as store_stages
            store_stages(conn, rid, [(str(x.get("stage")), _dt(x["start_time"]), _dt(x["end_time"]))
                                     for x in (s.get("sleep_stage_intervals") or []) if x.get("start_time") and x.get("end_time")])
            conn.execute(pg_insert(db.sleep_details).values(
                record_id=rid, sleep_total_duration_minutes=None if secs is None else round(secs / 60),
                sleep_time_in_bed_minutes=None if s.get("time_in_bed_seconds") is None else round(s["time_in_bed_seconds"] / 60),
                sleep_efficiency_score=s.get("efficiency_percent"),
                sleep_deep_minutes=stg.get("deep_minutes"), sleep_rem_minutes=stg.get("rem_minutes"),
                sleep_light_minutes=stg.get("light_minutes"), sleep_awake_minutes=stg.get("awake_minutes"),
                is_nap=bool(s.get("is_nap")), provider_state=None if s.get("is_final", True) else "not_final",
            ).on_conflict_do_nothing())
            counts["sleep_sessions"] += 1
        for w in workouts:
            rid = _did("workout", w["id"])
            conn.execute(pg_insert(db.event_record).values(
                id=rid, external_id=str(w["id"]), data_source_id=src_for(w.get("source")), category="workout",
                type=(w.get("type") or "")[:32] or None, source_name=(w.get("source") or {}).get("provider"),
                duration_seconds=w.get("duration_seconds"), start_datetime=_dt(w["start_time"]),
                end_datetime=_dt(w["end_time"]), zone_offset=w.get("zone_offset")).on_conflict_do_nothing())
            conn.execute(pg_insert(db.workout_details).values(
                record_id=rid, heart_rate_avg=w.get("avg_heart_rate_bpm"), heart_rate_max=w.get("max_heart_rate_bpm"),
                energy_burned=w.get("calories_kcal"), distance=w.get("distance_meters"), steps_count=w.get("steps_count"),
            ).on_conflict_do_nothing())
            counts["workouts"] += 1
        for h in scores:
            comps = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (h.get("components") or {}).items()}
            conn.execute(pg_insert(db.health_score).values(
                id=_did("score", h["id"]), user_id=pid, data_source_id=src_for(h.get("source")),
                provider=h.get("provider") or provider, category=str(h.get("category")), value=h.get("value"),
                qualifier=(h.get("qualifier") or None) and str(h["qualifier"])[:32], recorded_at=_dt(h["recorded_at"]),
                zone_offset=h.get("zone_offset"), components=comps or None).on_conflict_do_nothing())
            counts["scores"] += 1

        counts["wear_days"] = recompute_wear(conn, pid, start - fix, end, off)
        counts["overnight_hr_days"] = recompute_overnight_hr(conn, pid, start - fix, end, off)
        counts["utc_offset"] = fmt_offset(off)
        conn.execute(update(db.user_connection).where(db.user_connection.c.user_id == pid).values(last_synced_at=now()))
    return counts


def _upsert_samples(conn, rows: List[dict]) -> int:
    if not rows:
        return 0
    rows = list({(r["data_source_id"], r["series_type_definition_id"], r["recorded_at"]): r for r in rows}.values())
    for i in range(0, len(rows), 2000):
        stmt = pg_insert(db.series_sample).values(rows[i:i + 2000])
        conn.execute(stmt.on_conflict_do_update(constraint="uq_series_sample_source_type_time", set_={
            "value": stmt.excluded.value, "window_seconds": stmt.excluded.window_seconds, "zone_offset": stmt.excluded.zone_offset}))
    return len(rows)


def _sync_sources(conn, pid, provider, conn_id, sources: List[dict]):
    """Mirror OW's data sources (device provenance); return a resolver SourceMetadata -> local data_source id."""
    by_device, first = {}, None
    for s in sources:
        if s.get("provider") not in (provider, None):
            continue
        sid = uuid.UUID(str(s["id"]))
        raw_model = s.get("device_model") or s.get("device_name") or s.get("display_name")
        vals = dict(user_id=pid, provider=provider, user_connection_id=conn_id,
                    device_model=normalise_model(provider, raw_model), software_version=s.get("software_version"),
                    source="open_wearables", device_type=s.get("device_type"),
                    original_source_name=(s.get("original_source_name") or s.get("display_name") or provider)[:100])
        stmt = pg_insert(db.data_source).values(id=sid, **vals)
        conn.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=vals))
        for key in (s.get("device_model"), s.get("device_name"), s.get("display_name"), s.get("source")):
            if key:
                by_device.setdefault(str(key), sid)
        first = first or sid
    if first is None:
        # OW has no data source listed yet: keep provenance at the provider level.
        first = _did("source", pid, provider)
        stmt = pg_insert(db.data_source).values(id=first, user_id=pid, provider=provider, user_connection_id=conn_id,
                                                source="open_wearables", original_source_name=provider)
        conn.execute(stmt.on_conflict_do_nothing())

    def resolve(meta: Optional[dict]):
        meta = meta or {}
        for key in (meta.get("device"), meta.get("device_name"), meta.get("source")):
            if key and str(key) in by_device:
                return by_device[str(key)]
        return first
    return resolve


# ================================================================================================ wear
def wear_intervals(hr_times: List[datetime], workouts: Iterable[Tuple[datetime, datetime]] = ()) -> List[Tuple[datetime, datetime]]:
    """Worn intervals inferred from continuous HR. Each sample covers the time to the next one, unless
    the gap is longer than 2.5x the device's regular sampling interval (10-20 min): then it was off.
    The regular interval ignores bursts of dense samples (e.g. live HR while an app is open), which
    would otherwise make normal 5-minute gaps look like "not worn".
    Workout intervals count as worn (some devices pause continuous HR during a recorded workout)."""
    ts = sorted(set(hr_times))
    if not ts:
        return list(workouts)
    gaps = [(b - a).total_seconds() for a, b in zip(ts, ts[1:]) if b > a]
    regular = [g for g in gaps if g >= 30]
    step = median(regular) if regular else (median(gaps) if gaps else 300)
    max_gap = timedelta(seconds=min(max(2.5 * step, 600), 1200))
    cover = timedelta(seconds=min(step, max_gap.total_seconds()))
    out = []
    for i, t in enumerate(ts):
        nxt = ts[i + 1] if i + 1 < len(ts) else None
        out.append((t, nxt if nxt is not None and nxt - t <= max_gap else t + cover))
    out.extend(workouts)
    out.sort()
    merged = []
    for a, b in out:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _hr_times_values(conn, pid, t0, t1):
    hr_type = conn.execute(select(db.series_type_definition.c.id).where(db.series_type_definition.c.code == "heart_rate")).scalar()
    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == pid)
    return conn.execute(select(db.series_sample.c.recorded_at, db.series_sample.c.value).where(
        db.series_sample.c.data_source_id.in_(srcs), db.series_sample.c.series_type_definition_id == hr_type,
        db.series_sample.c.window_seconds.is_(None),
        db.series_sample.c.recorded_at >= t0, db.series_sample.c.recorded_at < t1).order_by(db.series_sample.c.recorded_at)).all()


def recompute_wear(conn, pid, start: datetime, end: datetime, off: Optional[timedelta] = None) -> int:
    """daily_wear for each local day in the window, from continuous HR in the local tables.
    No HR at all that day -> no row ("no data"). The last day counts only up to the last HR sample."""
    off = patient_offset(conn, pid) if off is None else off
    d0, d1 = local_date(start, off), local_date(end, off)
    t0, t1 = local_midnight(d0 - timedelta(days=1), off), local_midnight(d1 + timedelta(days=1), off)
    times = [r[0] for r in _hr_times_values(conn, pid, t0, t1)]
    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == pid)
    wk = [(a, b) for a, b in conn.execute(select(db.event_record.c.start_datetime, db.event_record.c.end_datetime).where(
        db.event_record.c.data_source_id.in_(srcs), db.event_record.c.category == "workout",
        db.event_record.c.end_datetime >= t0, db.event_record.c.start_datetime < t1))]
    conn.execute(delete(db.daily_wear).where(db.daily_wear.c.patient_id == pid, db.daily_wear.c.date >= d0, db.daily_wear.c.date <= d1))
    if not times:
        return 0
    last = max(times)
    hr_type = conn.execute(select(db.series_type_definition.c.id).where(db.series_type_definition.c.code == "heart_rate")).scalar()
    first_ever = conn.execute(select(func.min(db.series_sample.c.recorded_at)).where(  # before it: unknown, not "not worn"
        db.series_sample.c.data_source_id.in_(srcs), db.series_sample.c.series_type_definition_id == hr_type,
        db.series_sample.c.window_seconds.is_(None))).scalar() or min(times)
    intervals = wear_intervals(times, wk)
    src = conn.execute(select(db.data_source.c.id).where(db.data_source.c.user_id == pid)).scalar()
    n, d = 0, d0
    while d <= d1:
        ds = max(local_midnight(d, off), first_ever)
        de = min(local_midnight(d + timedelta(days=1), off), max(last, ds))
        if de > ds:
            worn = sum(max(0.0, (min(b, de) - max(a, ds)).total_seconds()) for a, b in intervals)
            if worn > 0:
                conn.execute(insert(db.daily_wear).values(patient_id=pid, date=d, data_source_id=src,
                                                          wear_minutes=round(worn / 60),
                                                          window_minutes=round((de - ds).total_seconds() / 60)))
                n += 1
        d += timedelta(days=1)
    return n


NIGHT_HOURS = (0, 7)          # local clock window for the overnight resting HR
RHR_WINDOW_MIN = 30           # rolling window
RHR_MIN_FILLED = 25           # minutes with data needed inside one window
RHR_MIN_NIGHT_MIN = 180       # minutes with data needed in the night window
RHR_CARRY_MIN = 6             # a sample stands for the following minutes up to this (5-min cadence)


def lowest_rolling_mean(samples: List[Tuple[datetime, float]], t0: datetime, t1: datetime) -> Optional[Tuple[float, datetime]]:
    """Lowest 30-min average HR in [t0, t1) from irregular samples: 1-min bins (mean of samples), a sample
    carried forward up to 6 min, windows with >= 25 filled minutes. None if < 3 h of data."""
    n = int((t1 - t0).total_seconds() // 60)
    bins: Dict[int, List[float]] = {}
    for at, v in samples:
        i = int((at - t0).total_seconds() // 60)
        if 0 <= i < n:
            bins.setdefault(i, []).append(float(v))
    minute = [None] * n
    last_i, last_v = None, None
    for i in range(n):
        if i in bins:
            last_i, last_v = i, sum(bins[i]) / len(bins[i])
            minute[i] = last_v
        elif last_i is not None and i - last_i <= RHR_CARRY_MIN:
            minute[i] = last_v
    if sum(1 for v in minute if v is not None) < RHR_MIN_NIGHT_MIN:
        return None
    best = None
    for i in range(0, n - RHR_WINDOW_MIN + 1):
        w = [v for v in minute[i:i + RHR_WINDOW_MIN] if v is not None]
        if len(w) >= RHR_MIN_FILLED:
            m = sum(w) / len(w)
            if best is None or m < best[0]:
                best = (m, t0 + timedelta(minutes=i))
    return best


def recompute_overnight_hr(conn, pid, start: datetime, end: datetime, off: Optional[timedelta] = None) -> int:
    """This app's overnight resting HR per local night (keyed to the wake-up date), from continuous HR."""
    off = patient_offset(conn, pid) if off is None else off
    d0, d1 = local_date(start, off), local_date(end, off)
    rid = conn.execute(select(db.series_type_definition.c.id).where(db.series_type_definition.c.code == "resting_heart_rate_app")).scalar()
    srcs = select(db.data_source.c.id).where(db.data_source.c.user_id == pid)
    conn.execute(delete(db.series_sample).where(db.series_sample.c.data_source_id.in_(srcs), db.series_sample.c.series_type_definition_id == rid,
                                                db.series_sample.c.recorded_at >= datetime.combine(d0, time(0), timezone.utc),
                                                db.series_sample.c.recorded_at <= datetime.combine(d1, time(0), timezone.utc)))
    src = conn.execute(select(db.data_source.c.id).where(db.data_source.c.user_id == pid)).scalar()
    samples = [(a, float(v)) for a, v in _hr_times_values(conn, pid, local_midnight(d0, off), local_midnight(d1 + timedelta(days=1), off))]
    n, d = 0, d0
    while d <= d1:
        t0 = local_midnight(d, off) + timedelta(hours=NIGHT_HOURS[0])
        t1 = local_midnight(d, off) + timedelta(hours=NIGHT_HOURS[1])
        best = lowest_rolling_mean([x for x in samples if t0 <= x[0] < t1], t0, t1)
        if best:
            conn.execute(insert(db.series_sample).values(
                external_id="app:lowest30min_00-07_local:v1", data_source_id=src, series_type_definition_id=rid,
                recorded_at=datetime.combine(d, time(0), timezone.utc), zone_offset=fmt_offset(off), window_seconds=DAY,
                value=round(best[0], 1)))
            n += 1
        d += timedelta(days=1)
    return n


# ============================================================================================ worker
def schedule_due(conn) -> int:
    """Queue a scheduled pull for connected (real) patients whose last pull is older than the interval."""
    cutoff = now() - timedelta(hours=config.OW_SYNC_INTERVAL_HOURS)
    last = (select(db.ow_sync_job.c.patient_id, func.max(db.ow_sync_job.c.created_at).label("at"))
            .group_by(db.ow_sync_job.c.patient_id).subquery())
    q = (select(db.patient.c.id).join(db.ow_user, db.ow_user.c.id == db.patient.c.id)
         .outerjoin(last, last.c.patient_id == db.patient.c.id)
         .where(db.patient.c.connection_status == "connected", db.ow_user.c.is_seed.is_(False),
                db.patient.c.open_wearables_user_id.is_not(None), or_(last.c.at.is_(None), last.c.at < cutoff)))
    ids = [r[0] for r in conn.execute(q)]
    for pid in ids:
        enqueue(conn, pid, "scheduled")
    return len(ids)


def check_pending(conn) -> int:
    """Ask OW about patients with an open invite: every 20 s for an hour after the patient opened the
    link (or since the last check), every 10 min otherwise. An invite that expired unused -> error."""
    t = now()
    rows = conn.execute(select(db.patient).where(db.patient.c.connection_status == "pending")).mappings().all()
    n = 0
    for p in rows:
        p = dict(p)
        inv = latest_invite(conn, p["id"])
        state = invite_state(inv, t)
        if state == "expired":
            conn.execute(update(db.patient).where(db.patient.c.id == p["id"]).values(
                connection_status="error", connection_checked_at=t,
                connection_message=f"The invite link expired on {inv['expires_at']:%d %b %Y} before the device was connected. "
                                   "Send the patient a new link."))
            continue
        if state not in ("sent", "opened"):
            continue
        recent = (inv.get("opened_at") and t - inv["opened_at"] < timedelta(hours=1))
        last = p.get("connection_checked_at")
        if last and t - last < (timedelta(seconds=15) if recent else timedelta(minutes=10)):
            continue
        try:
            check_connection(conn, p)
            n += 1
        except OWError as e:
            log.warning("Connection check for %s failed: %s", p["id"], e.message)
    return n


def backfill_missing_stages() -> int:
    """Re-pull (90 days) real connected patients whose stored nights have no stage timeline, e.g. nights
    copied before the timeline was stored. Runs once when the worker starts."""
    from .sleep import load as load_stages  # noqa: F401  (keeps the import cheap at module load)
    q = text("""
        SELECT DISTINCT p.id FROM app.patient p
        JOIN ow."user" u ON u.id = p.id AND u.is_seed = false
        JOIN ow.data_source s ON s.user_id = p.id
        JOIN ow.event_record e ON e.data_source_id = s.id AND e.category = 'sleep'
        WHERE p.connection_status = 'connected' AND p.open_wearables_user_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM ow.sleep_stage_interval i WHERE i.record_id = e.id)""")
    with db.engine.connect() as c:
        ids = [r[0] for r in c.execute(q)]
    for pid in ids:
        with db.engine.connect() as c:
            p = dict(c.execute(select(db.patient).where(db.patient.c.id == pid)).mappings().one())
        try:
            pull(p, now() - timedelta(days=config.OW_HISTORY_DAYS), now())
        except OWError as e:
            log.warning("Stage backfill for %s failed: %s", pid, e.message)
    if ids:
        log.info("Re-pulled %d patient(s) to fill missing sleep-stage timelines.", len(ids))
    return len(ids)


def loop() -> None:
    log.info("Open Wearables sync worker started (scheduled pull every %s h).", config.OW_SYNC_INTERVAL_HOURS)
    if not client().configured:
        log.warning("OPEN_WEARABLES_BASE_URL / OPEN_WEARABLES_API_KEY not set: the worker will only report errors.")
    with db.engine.begin() as c:  # jobs a previous worker left half-done
        c.execute(update(db.ow_sync_job).where(db.ow_sync_job.c.status == "running").values(
            status="error", finished_at=now(), stage="Failed", error="Interrupted (the sync worker restarted)."))
    try:
        backfill_missing_stages()
    except Exception:  # noqa: BLE001 - never block the worker on this
        log.exception("Sleep-stage backfill failed")
    last_sched = last_pending = 0.0
    while True:
        try:
            if _time.monotonic() - last_pending > 20:
                with db.engine.begin() as c:
                    check_pending(c)
                last_pending = _time.monotonic()
            if _time.monotonic() - last_sched > 600:
                with db.engine.begin() as c:
                    n = schedule_due(c)
                if n:
                    log.info("Scheduled %d pull(s).", n)
                last_sched = _time.monotonic()
            jid = claim_next()
            if jid:
                run_job(jid)
                continue
        except Exception:  # noqa: BLE001
            log.exception("Worker iteration failed")
        _time.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if "--loop" in sys.argv:
        loop()
