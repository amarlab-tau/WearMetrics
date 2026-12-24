"""Open Wearables integration, with the OW client replaced by an in-memory fake (no network)."""
import io
import json
import logging
import urllib.error
from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app import db, ow_client, ow_sync
from app.ow_client import OpenWearables, OWError

from test_api import H, client  # noqa: E402

SECRET = "owk-test-secret-should-never-leak-123"
GROUP = "Insomnia program (CBT-I)"
TODAY = datetime.now(timezone.utc).date()
D3, D2, D1 = TODAY - timedelta(days=3), TODAY - timedelta(days=2), TODAY - timedelta(days=1)


def at(d: date, h=0, m=0) -> str:
    return datetime.combine(d, time(h, m), timezone.utc).isoformat()


class FakeOW:
    """Implements the subset of OpenWearables used by the app, with canned Polar Loop data."""
    configured = True

    def __init__(self):
        self.users, self.active, self.calls = {}, set(), []
        self.status = {}          # user -> connection status override (e.g. 'revoked')
        self.down = False
        self.runs = []            # OW's own pulls from Polar; a request adds a finished one
        src = {"provider": "polar", "device": "Polar Loop"}
        cont = {"provider": "polar"}   # as in real Open Wearables data: continuous HR carries no device
        self.series = []
        for i in range(288):                                    # D3: worn all day (5-min samples)
            self.series.append({"type": "heart_rate", "timestamp": at(D3) if i == 0 else
                                (datetime.combine(D3, time(0), timezone.utc) + timedelta(minutes=5 * i)).isoformat(),
                                "value": 60 + i % 7, "source": cont})
        for i in range(217):                                    # D2: 00:00-18:00 only -> 75 % worn
            self.series.append({"type": "heart_rate", "value": 64,
                                "timestamp": (datetime.combine(D2, time(0), timezone.utc) + timedelta(minutes=5 * i)).isoformat(),
                                "source": cont})
        # D1: nothing at all -> "no data". Today: a few samples, so the data runs past D2 (D2 is a full day).
        for i in range(7):
            self.series.append({"type": "heart_rate", "value": 66, "source": cont,
                                "timestamp": (datetime.combine(TODAY, time(0), timezone.utc) + timedelta(minutes=5 * i)).isoformat()})
        self.series += [  # Polar Nightly Recharge HRV: one nightly value (a period) + per-5-min values inside the night
            {"type": "heart_rate_variability_rmssd", "timestamp": at(D3), "value": 42, "period_end": at(D3 + timedelta(days=1)),
             "source": src},
            {"type": "heart_rate_variability_rmssd", "timestamp": at(D3, 1, 0), "value": 80, "window_seconds": 300, "source": src},
            {"type": "respiratory_rate", "timestamp": at(D3), "value": 14.5, "window_seconds": 86400, "source": src},
        ]
        self.sleeps = [{"id": "sleep-d3", "start_time": at(D3 - timedelta(days=1), 22), "end_time": at(D3, 6), "zone_offset": "+00:00",
                        "source": src, "duration_seconds": 8 * 3600, "sleep_duration_seconds": 7 * 3600,
                        "time_in_bed_seconds": 8 * 3600, "efficiency_percent": 87.5,
                        "stages": {"deep_minutes": 80, "light_minutes": 250, "rem_minutes": 90, "awake_minutes": 60},
                        "is_nap": False, "is_final": True}]
        self.workouts_ = [{"id": "wk-1", "type": "running", "start_time": at(D3, 10), "end_time": at(D3, 10, 45),
                           "duration_seconds": 2700, "source": src, "avg_heart_rate_bpm": 141, "max_heart_rate_bpm": 168,
                           "calories_kcal": 420.0, "distance_meters": 6100.0}]
        self.activity = [{"date": D3.isoformat(), "source": {"provider": "polar"}, "steps": 8123,
                          "active_calories_kcal": 510, "active_minutes": 74}]
        self.scores = [{"id": "hs-1", "category": "recovery", "value": 4, "qualifier": "OK", "recorded_at": at(D3),
                        "provider": "polar", "source": src,
                        "components": {"heart_rate_avg": {"value": 55}, "ans_charge": {"value": 2.1}}}]

    def _net(self, name):
        self.calls.append(name)
        if self.down:
            raise OWError("Cannot reach Open Wearables at http://ow.test. Is it running?", kind="unreachable")

    def create_user(self, external_user_id):
        self._net("create_user")
        uid = f"00000000-0000-4000-8000-{len(self.users) + 1:012d}"
        self.users[uid] = external_user_id
        return {"id": uid}

    def mint_connect_token(self, user_id):
        self._net("connect_token")
        self.tokens = getattr(self, "tokens", 0) + 1
        return {"token": f"ct-{user_id}-{self.tokens}", "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
                "pair_url": f"http://localhost:3000/users/{user_id}/pair?t=ct"}

    def authorization_url_for_patient(self, provider, user_id, connect_token, redirect_uri):
        self._net("authorize")
        self.last_authorize = {"provider": provider, "user_id": user_id, "token": connect_token, "redirect_uri": redirect_uri}
        return f"https://flow.polar.com/oauth2/authorization?client_id=x&state={user_id}"

    def connections(self, user_id):
        self._net("connections")
        if user_id in self.status:
            return [{"id": "11111111-1111-4111-8111-111111111111", "provider": "polar", "status": self.status[user_id],
                     "created_at": at(D3)}]
        return [{"id": "11111111-1111-4111-8111-111111111111", "provider": "polar", "status": "active",
                 "created_at": at(D3)}] if user_id in self.active else []

    def data_sources(self, user_id):
        self._net("data_sources")
        return [{"id": "22222222-2222-4222-8222-222222222222", "provider": "polar", "device_model": "Polar Loop",
                 "original_source_name": "Polar", "device_type": "band"}]

    def _run(self):
        self.runs.append({"provider": "polar", "status": "completed", "started_at": datetime.now(timezone.utc).isoformat()})

    def request_sync(self, provider, user_id):
        self._net("request_sync")
        self._run()
        return {"success": True}

    def request_historical_sync(self, provider, user_id, days):
        self._net(f"historical:{days}")
        self._run()
        return {}

    def sync_runs(self, user_id, limit=20):
        self._net("sync_runs")
        return list(self.runs)

    def timeseries(self, user_id, start, end, types, provider=None):
        self._net("timeseries")
        return [s for s in self.series if s["type"] in types]

    def sleep_sessions(self, user_id, start, end, provider=None):
        self._net("sleep")
        return self.sleeps

    def workouts(self, user_id, start, end, provider=None):
        self._net("workouts")
        return self.workouts_

    def activity_summaries(self, user_id, start, end):
        self._net("activity")
        return self.activity

    def health_scores(self, user_id, start, end, provider=None):
        self._net("health_scores")
        return self.scores


@pytest.fixture
def ow():
    fake = FakeOW()
    ow_client.set_client(fake)
    yield fake
    ow_client.set_client(None)


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with db.engine.begin() as c:
        ids = [r[0] for r in c.execute(select(db.patient.c.id).where(db.patient.c.label.like("OWTEST-%")))]
        if ids:
            c.execute(delete(db.ow_user).where(db.ow_user.c.id.in_(ids)))


def _fresh(pid):
    """Clear the 3-second re-check cache so the next status call asks OW again."""
    with db.engine.begin() as conn:
        conn.execute(db.patient.update().where(db.patient.c.id == pid).values(connection_checked_at=None))


def _gid(c):
    return next(g["id"] for g in c.get("/api/groups").json() if g["name"] == GROUP)


def _new_patient(c, code="OWTEST-01"):
    r = c.post("/api/patients", headers=H, json={"study_code": code, "group_id": _gid(c), "device_provider": "polar",
                                                 "enrolled_on": TODAY.isoformat()})
    assert r.status_code == 201, r.text
    return r.json()


def _invite(c, pid):
    r = c.post(f"/api/patients/{pid}/invite", headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def _patient_opens(link):
    """The patient's own browser: no clinician session."""
    anon = client()
    path = link.split("://", 1)[1].split("/", 1)[1]
    return anon, "/" + path


def _connect_and_sync(c, ow, pid):
    link = _invite(c, pid)["link"]
    anon, path = _patient_opens(link)
    assert anon.post(path, follow_redirects=False).status_code == 303
    with db.engine.connect() as conn:
        uid = conn.execute(select(db.patient.c.open_wearables_user_id).where(db.patient.c.id == pid)).scalar()
    ow.active.add(uid)
    _fresh(pid)
    assert c.get(f"/api/patients/{pid}/connection").json()["connection_status"] == "connected"
    jid = ow_sync.claim_next()
    assert jid
    job = ow_sync.run_job(jid, ow=ow, wait_seconds=0)
    assert job["status"] == "done", job
    return job


# ------------------------------------------------------------------------------- users + connection
def test_adding_patient_creates_ow_user(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    assert p["open_wearables_user_id"] in ow.users
    assert ow.users[p["open_wearables_user_id"]] == p["id"]  # only our internal id goes to OW: no study code, no name
    assert p["warning"] is None


def test_patient_is_saved_when_ow_is_down(ow):
    ow.down = True
    c = client("dr.katz")
    p = _new_patient(c)
    assert p["open_wearables_user_id"] is None and "could not be created" in p["warning"]
    ow.down = False
    _invite(c, p["id"])                                        # retried when the first link is made
    with db.engine.connect() as conn:
        assert conn.execute(select(db.patient.c.open_wearables_user_id).where(db.patient.c.id == p["id"])).scalar()


def test_invite_link_qr_and_status(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    r = _invite(c, p["id"])
    assert r["link"].startswith("https://testserver/connect/") and r["connection_status"] == "pending"
    assert r["qr_svg"].lstrip().startswith("<svg") and r["invite"]["state"] == "sent"
    exp = datetime.fromisoformat(r["invite"]["expires_at"])
    assert timedelta(days=6, hours=23) < exp - datetime.now(timezone.utc) <= timedelta(days=7)  # OW's expires_at
    view = c.get(f"/api/patients/{p['id']}/connection").json()
    assert view["connection_status"] == "pending" and view["invite"]["sent_at"]
    g = next(x for x in c.get("/api/overview").json()["groups"] if x["name"] == GROUP)
    row = next(a for a in g["awaiting"] if a["id"] == p["id"])
    assert row["connection_status"] == "pending" and row["invite"]["state"] == "sent" and row["invite"]["sent_at"]
    with db.engine.connect() as conn:                          # only a hash of the link's token is stored
        inv = conn.execute(select(db.connection_invite).where(db.connection_invite.c.patient_id == p["id"])).mappings().one()
    assert r["link"].rsplit("/", 1)[1] not in json.dumps({k: str(v) for k, v in inv.items()})


def test_patient_page_and_sign_in_use_the_patients_own_token(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    anon, path = _patient_opens(_invite(c, p["id"])["link"])
    page = anon.get(path)
    assert page.status_code == 200 and "Connect Polar" in page.text and "your own" in page.text
    assert "/assets/" not in page.text and "OWTEST" not in page.text and "Insomnia" not in page.text  # no clinician UI, no details
    assert page.headers["cache-control"] == "no-store" and "noindex" in page.headers["x-robots-tag"]
    r = anon.post(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("https://flow.polar.com/")
    a = ow.last_authorize
    assert a["token"].startswith("ct-") and a["provider"] == "polar"                 # connect token, not the API key
    assert a["redirect_uri"] == f"http://localhost:3000/users/{a['user_id']}/pair/success?provider=polar"
    assert c.get(f"/api/patients/{p['id']}/connection").json()["invite"]["state"] == "opened"
    # Connected only once Open Wearables says so.
    _fresh(p["id"])
    assert c.get(f"/api/patients/{p['id']}/connection").json()["connection_status"] == "pending"
    ow.active.add(a["user_id"])
    _fresh(p["id"])
    view = c.get(f"/api/patients/{p['id']}/connection").json()
    assert view["connection_status"] == "connected" and view["invite"]["state"] == "connected"
    assert view["latest_job"]["trigger"] == "connected"
    done = anon.get(path)
    assert "Device connected" in done.text and "You can close this page" in done.text
    assert c.post(f"/api/patients/{p['id']}/invite", headers=H).status_code == 409   # already connected


def test_new_link_replaces_old_and_expired_links_fail(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    anon, old = _patient_opens(_invite(c, p["id"])["link"])
    _, new = _patient_opens(_invite(c, p["id"])["link"])
    assert anon.get(old).status_code == 410 and anon.post(old, follow_redirects=False).status_code == 410
    assert anon.get(new).status_code == 200
    assert c.get(f"/api/patients/{p['id']}/connection").json()["invite"]["state"] == "sent"
    with db.engine.begin() as conn:                            # let the newest link run out
        conn.execute(db.connection_invite.update().where(db.connection_invite.c.patient_id == p["id"]).values(
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    assert anon.get(new).status_code == 410
    with db.engine.begin() as conn:
        ow_sync.check_pending(conn)
    view = c.get(f"/api/patients/{p['id']}/connection").json()
    assert view["connection_status"] == "error" and "expired" in view["message"] and view["invite"]["state"] == "expired"
    assert _invite(c, p["id"])["invite"]["state"] == "sent"    # re-send after expiry
    assert anon.get("/connect/not-a-real-token").status_code == 410


def test_revoked_at_polar_becomes_error(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    with db.engine.connect() as conn:
        uid = conn.execute(select(db.patient.c.open_wearables_user_id).where(db.patient.c.id == p["id"])).scalar()
    ow.status[uid] = "revoked"
    _fresh(p["id"])
    view = c.get(f"/api/patients/{p['id']}/connection").json()
    assert view["connection_status"] == "error" and "revoked" in view["message"]


def test_invite_errors(ow):
    c = client("dr.katz")
    demo = c.get("/api/overview").json()["groups"][0]["patients"][0]["id"]
    assert c.post(f"/api/patients/{demo}/invite", headers=H).status_code == 400    # demo patient: synthetic only
    other = client("dr.levi").get("/api/overview").json()["groups"][0]["patients"][0]["id"]
    assert c.post(f"/api/patients/{other}/invite", headers=H).status_code == 404   # not my group
    p = _new_patient(c)
    assert c.post(f"/api/patients/{p['id']}/connect", headers=H).status_code in (404, 405)  # clinician sign-in is gone
    ow.down = True
    r = c.post(f"/api/patients/{p['id']}/invite", headers=H)
    assert r.status_code == 503 and r.json()["detail"]["source"] == "open_wearables"
    assert c.post(f"/api/patients/{p['id']}/sync", headers=H).status_code == 409  # not connected yet
    ow.down = False
    anon, path = _patient_opens(_invite(c, p["id"])["link"])
    ow.down = True
    r = anon.post(path, follow_redirects=False)
    assert r.status_code == 502 and "Try again" in r.text


# -------------------------------------------------------------------------------------------- sync
def test_sync_pulls_data_into_my_tables(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    job = _connect_and_sync(c, ow, p["id"])
    assert "historical:90" in ow.calls                       # first sync after connecting: 90 days
    assert job["counts"]["heart_rate_samples"] == 288 + 217 + 7
    assert job["counts"]["nightly_values"] == 2              # the per-5-min HRV value was not used as nightly HRV
    d = c.get(f"/api/patients/{p['id']}").json()
    assert d["connected"] and d["real"] and d["device"]["device_model"] == "Polar Loop"
    assert d["device"]["provider"] == "polar"                # provenance: provider + model from OW's data source
    m = d["metrics"]
    by = lambda k: {pt["date"]: pt["value"] for pt in m[k]["series"]}  # noqa: E731
    assert by("hrv")[D3.isoformat()] == 42
    assert by("resting_hr")[D3.isoformat()] == 55            # Nightly Recharge overnight HR
    assert by("respiratory_rate")[D3.isoformat()] == 14.5
    assert by("steps")[D3.isoformat()] == 8123
    assert by("sleep_duration")[D3.isoformat()] == 420
    assert d["workouts"][0]["type"] == "running" and d["workouts"][0]["heart_rate_avg"] == 141


def test_not_provided_is_separate_from_not_worn(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    d = c.get(f"/api/patients/{p['id']}").json()
    status = {x["date"]: x for x in d["days"]}
    assert status[D3.isoformat()]["status"] == "ok"
    assert status[D2.isoformat()]["status"] == "low_wear" and status[D2.isoformat()]["wear_coverage"] == pytest.approx(0.75, abs=0.01)
    assert status[D1.isoformat()]["status"] == "missing"     # no heart rate at all: not worn / no data
    assert d["metrics"]["spo2"]["available"] is False         # Polar Loop: no SpO2 sensor -> "not available"
    assert "SpO₂" in d["metrics"]["spo2"]["na_reason"] and "Polar Loop" in d["metrics"]["spo2"]["na_reason"]
    hrv = {pt["date"]: pt for pt in d["metrics"]["hrv"]["series"]}
    assert hrv[D1.isoformat()]["state"] == "missing"


def test_nightly_hrv_and_breathing_from_5min_values_or_device_average(ow):
    """No nightly average in Open Wearables: HRV = mean of the 5-min values in the first 4 h of sleep (this app);
    breathing = Polar's own Nightly Recharge average when the recovery record has it."""
    ow.series = [x for x in ow.series if x["type"] not in ("heart_rate_variability_rmssd", "respiratory_rate")]
    night = datetime.combine(D3 - timedelta(days=1), time(22), timezone.utc)          # sleep 22:00 -> 06:00
    for minutes, v in ((10, 40), (40, 44), (200, 42), (300, 90)):                    # 300 min: after the first 4 h
        ow.series.append({"type": "heart_rate_variability_rmssd", "timestamp": (night + timedelta(minutes=minutes)).isoformat(),
                          "value": v, "window_seconds": 300, "source": {"provider": "polar"}})
    ow.series.append({"type": "respiratory_rate", "timestamp": (night + timedelta(minutes=30)).isoformat(), "value": 13.0,
                      "source": {"provider": "polar"}})
    ow.scores[0]["components"]["breathing_rate_avg"] = {"value": 15.2}
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    m = c.get(f"/api/patients/{p['id']}").json()["metrics"]
    by = lambda k: {pt["date"]: pt["value"] for pt in m[k]["series"]}  # noqa: E731
    assert by("hrv")[D3.isoformat()] == 42                                         # (40 + 44 + 42) / 3
    assert by("respiratory_rate")[D3.isoformat()] == 15.2                          # device average wins
    with db.engine.connect() as conn:
        origins = set(conn.execute(select(db.series_sample.c.external_id).join(db.data_source).where(
            db.data_source.c.user_id == p["id"], db.series_sample.c.window_seconds == 86400,
            db.series_sample.c.external_id.is_not(None))).scalars())
    assert "app:mean_5min_first4h_of_sleep:v1" in origins and "device:nightly_recharge:breathing_rate_avg" in origins
    s = c.get(f"/api/patients/{p['id']}/summary", params={"scope": "week"}).json()["cards"]
    assert s["hrv"]["days_with_data"] == 1 and s["breathing"]["source"]


def test_steps_summed_from_minutes_when_no_daily_summary(ow):
    ow.activity = []
    src = {"provider": "polar"}
    ow.series += [{"type": "steps", "timestamp": at(D3, 9, m), "value": 100, "window_seconds": 60, "source": src} for m in range(30)]
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    steps = {pt["date"]: pt["value"] for pt in c.get(f"/api/patients/{p['id']}").json()["metrics"]["steps"]["series"]}
    assert steps[D3.isoformat()] == 3000 and steps[D2.isoformat()] is None


def test_resync_does_not_duplicate(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    r = c.post(f"/api/patients/{p['id']}/sync", headers=H)
    assert r.status_code == 202 and r.json()["trigger"] == "manual"
    assert c.post(f"/api/patients/{p['id']}/sync", headers=H).json()["id"] == r.json()["id"]  # already queued
    ow_sync.run_job(ow_sync.claim_next(), ow=ow, wait_seconds=0)
    assert "request_sync" in ow.calls
    with db.engine.connect() as conn:
        n = conn.execute(select(db.event_record.c.id).join(db.data_source).where(
            db.data_source.c.user_id == p["id"], db.event_record.c.category == "sleep")).all()
    assert len(n) == 1


def test_first_sync_does_not_repeat_ows_own_history_pull(ow):
    import time as t
    ow._run()  # OW already finished its automatic 90-day pull when the patient connected
    ow.runs[0]["started_at"] = (datetime.now(timezone.utc) - timedelta(seconds=13)).isoformat()  # before our job
    c = client("dr.katz")
    p = _new_patient(c)
    link = _invite(c, p["id"])["link"]
    anon, path = _patient_opens(link)
    anon.post(path, follow_redirects=False)
    ow.active.add(ow.last_authorize["user_id"])
    _fresh(p["id"])
    c.get(f"/api/patients/{p['id']}/connection")
    t0 = t.monotonic()
    job = ow_sync.run_job(ow_sync.claim_next(), ow=ow, wait_seconds=30)
    assert job["status"] == "done" and t.monotonic() - t0 < 5   # no waiting for a run that will never come
    assert not any(x.startswith("historical") for x in ow.calls)


def test_sync_failure_is_recorded_without_secrets(ow, caplog):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    c.post(f"/api/patients/{p['id']}/sync", headers=H)
    ow.down = True
    job = ow_sync.run_job(ow_sync.claim_next(), ow=ow, wait_seconds=0)
    assert job["status"] == "error" and "Cannot reach Open Wearables" in job["error"]
    assert c.get(f"/api/patients/{p['id']}/sync").json()["latest_job"]["status"] == "error"


def test_scheduler_only_queues_real_connected_patients(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    with db.engine.begin() as conn:
        conn.execute(db.ow_sync_job.update().where(db.ow_sync_job.c.patient_id == p["id"]).values(
            created_at=datetime.now(timezone.utc) - timedelta(hours=7)))
        assert ow_sync.schedule_due(conn) == 1                 # demo patients are never scheduled
        assert ow_sync.schedule_due(conn) == 0                 # not twice


def test_overview_lists_connected_real_patient(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    g = lambda: next(x for x in c.get("/api/overview").json()["groups"] if x["name"] == GROUP)  # noqa: E731
    assert p["id"] in {a["id"] for a in g()["awaiting"]}
    _connect_and_sync(c, ow, p["id"])
    row = next(x for x in g()["patients"] if x["id"] == p["id"])
    assert row["real"] is True and row["device"]["device_model"] == "Polar Loop"


def test_day_view_layers(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    d = c.get(f"/api/patients/{p['id']}/day", params={"day": D2.isoformat()}).json()
    assert d["intraday"] and len(d["samples"]) == 217
    worn = sum((datetime.fromisoformat(w["end"]) - datetime.fromisoformat(w["start"])).total_seconds() for w in d["worn"]) / 60
    assert 17.9 * 60 <= worn <= 18.1 * 60
    assert d["not_worn"] and d["not_worn"][-1]["end"].startswith(D1.isoformat())       # 18:05 -> midnight hatched
    assert d["max_hr"]["bpm"] == 64 and d["min_hr"]["basis"] == "night"                # no sleep session that night
    d3 = c.get(f"/api/patients/{p['id']}/day", params={"day": D3.isoformat()}).json()
    assert d3["main_sleep"] and d3["main_sleep"]["minutes"] == 420, (d3["sleeps"], d3["start"], d3["end"])
    assert d3["min_hr"]["basis"] == "sleep"
    assert d3["workouts"][0]["type"] == "running" and d3["resting_hr_app_window"]
    assert client("dr.levi").get(f"/api/patients/{p['id']}/day", params={"day": D2.isoformat()}).status_code == 404


def test_overnight_resting_hr_calculated_by_app(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    job = _connect_and_sync(c, ow, p["id"])
    assert job["counts"]["overnight_hr_days"] >= 1
    m = c.get(f"/api/patients/{p['id']}").json()["metrics"]
    app_rhr = {pt["date"]: pt["value"] for pt in m["resting_hr_app"]["series"]}
    assert 60 <= app_rhr[D3.isoformat()] <= 64                                          # D3 HR cycles 60..66
    assert m["resting_hr_app"]["owner"] == "this_app" and "calculated by this app" in m["resting_hr_app"]["label"].lower()
    assert {pt["date"]: pt["value"] for pt in m["resting_hr"]["series"]}[D3.isoformat()] == 55   # Polar's, side by side
    assert app_rhr[D2.isoformat()] is not None and app_rhr[D1.isoformat()] is None      # D1: nothing worn


def test_polar_local_times_are_shifted_to_utc(ow):
    """Open Wearables labels Polar's local clock times as UTC; with a +02:00 patient they move back 2 h."""
    for r in ow.workouts_ + ow.sleeps:   # every record carries the patient's offset, as in real data
        r["zone_offset"] = "+02:00"
    # heart rate from Polar's sleep record: already true UTC, labelled with the device
    ow.series.append({"type": "heart_rate", "timestamp": datetime.combine(D3, time(3, 2, 30), timezone.utc).isoformat(), "value": 55,
                      "source": {"provider": "polar", "device": "Polar Loop Gen 2"}})
    c = client("dr.katz")
    p = _new_patient(c)
    job = _connect_and_sync(c, ow, p["id"])
    assert job["counts"].get("polar_time_fix") == "+02:00", job["counts"]
    assert job["counts"]["utc_offset"] == "+02:00"
    with db.engine.connect() as conn:
        first = conn.execute(select(db.series_sample.c.recorded_at).join(db.data_source).join(db.series_type_definition).where(
            db.data_source.c.user_id == p["id"], db.series_type_definition.c.code == "heart_rate")
            .order_by(db.series_sample.c.recorded_at)).scalar()
    assert first == datetime.combine(D3, time(0), timezone.utc) - timedelta(hours=2)    # 00:00 local = 22:00 UTC
    with db.engine.connect() as conn:                                                    # sleep-record HR: not shifted
        night = conn.execute(select(db.series_sample.c.recorded_at).join(db.data_source).join(db.series_type_definition).where(
            db.data_source.c.user_id == p["id"], db.series_type_definition.c.code == "heart_rate",
            db.series_sample.c.recorded_at == datetime.combine(D3, time(3, 2, 30), timezone.utc))).scalar()
    assert night is not None
    d = c.get(f"/api/patients/{p['id']}/day", params={"day": D3.isoformat()}).json()
    assert d["utc_offset"] == "+02:00" and len(d["samples"]) == 289                     # the local day is whole again (+1 sleep HR)


def test_demo_patients_hide_metrics_not_in_demo_data(ow):
    c = client("dr.katz")
    pid = c.get("/api/overview").json()["groups"][0]["patients"][0]["id"]
    m = c.get(f"/api/patients/{pid}").json()["metrics"]
    for k in ("distance", "total_energy", "resting_hr_app"):
        assert m[k]["available"] is False and "demo" in m[k]["na_reason"]


def test_wear_ignores_dense_bursts_and_app_names():
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    regular = [t0 + timedelta(minutes=5 * i) for i in range(12 * 8)]             # 8 h at Polar's 5-min cadence
    burst = [t0 + timedelta(hours=2, seconds=3 * i) for i in range(900)]          # 45 min of live HR every 3 s
    iv = ow_sync.wear_intervals(regular + burst)
    assert len(iv) == 1 and iv[0][1] - iv[0][0] >= timedelta(hours=7, minutes=55)
    assert ow_sync.normalise_model("polar", "Polar Flow app") is None
    assert ow_sync.normalise_model("polar", "Polar Loop") == "Polar Loop"


def test_first_day_wear_counts_from_first_data():
    t0 = datetime(2026, 1, 1, 17, tzinfo=timezone.utc)
    iv = ow_sync.wear_intervals([t0 + timedelta(minutes=5 * i) for i in range(12 * 7)])  # 17:00 -> 24:00
    assert iv[0][0] == t0                                                               # nothing invented before 17:00


def test_wear_intervals_unit():
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ts = [t0 + timedelta(minutes=5 * i) for i in range(13)] + [t0 + timedelta(hours=3, minutes=5 * i) for i in range(13)]
    iv = ow_sync.wear_intervals(ts)
    assert len(iv) == 2                                         # the 2-hour gap is "not worn"
    assert iv[0] == (t0, t0 + timedelta(minutes=65))            # last sample before the gap covers one interval


# --------------------------------------------------------------------------------- client itself
class _Resp(io.BytesIO):
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_client_sends_key_header_and_hides_it(monkeypatch, caplog):
    seen = {}

    def fake_urlopen(req, timeout):
        seen["headers"], seen["url"], seen["timeout"] = dict(req.header_items()), req.full_url, timeout
        return _Resp(json.dumps({"authorization_url": "https://flow.polar.com/x"}).encode())
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    caplog.set_level(logging.DEBUG)
    ow = OpenWearables("http://ow.test", SECRET, timeout=7)
    assert ow.authorization_url_for_patient("polar", "u-1", "ct-1", "http://localhost:3000/done") == "https://flow.polar.com/x"
    assert seen["headers"]["X-open-wearables-connect-token"] == "ct-1"
    assert "X-open-wearables-api-key" not in seen["headers"]        # the patient's call never carries the API key
    assert seen["url"].startswith("http://ow.test/api/v1/oauth/polar/authorize?user_id=u-1&redirect_uri=") and seen["timeout"] == 7
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout: (seen.update(headers=dict(req.header_items())), _Resp(b'{"id": "u"}'))[1])
    ow.get_user("u-1")
    assert seen["headers"]["X-open-wearables-api-key"] == SECRET
    assert SECRET not in repr(ow) and SECRET not in caplog.text


@pytest.mark.parametrize("code,kind,text", [(401, "auth", "refused the API key"), (404, "not_found", "not found"),
                                            (500, "server", "internal error"), (400, "bad_request", "rejected")])
def test_client_errors_are_clear(monkeypatch, code, kind, text):
    def fail(req, timeout):
        raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b'{"detail": "nope"}'))
    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(OWError) as e:
        OpenWearables("http://ow.test", SECRET).get_user("u-1")
    assert e.value.kind == kind and text in e.value.message and SECRET not in e.value.message


def test_client_unreachable_and_unconfigured(monkeypatch):
    def fail(req, timeout):
        raise urllib.error.URLError(ConnectionRefusedError())
    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(OWError) as e:
        OpenWearables("http://ow.test", SECRET).get_user("u")
    assert e.value.kind == "unreachable" and "Cannot reach Open Wearables" in e.value.message
    with pytest.raises(OWError) as e:
        OpenWearables("", "").get_user("u")
    assert e.value.kind == "not_configured"
