"""API tests against a real Postgres seeded with the demo data.

    DATABASE_URL=... python -m app.seed --reset && pytest -q
"""
import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update

os.environ.setdefault("ADMIN_PASSWORD", "admin-password-123")
from app import config, db  # noqa: E402
from app.auth import throttle  # noqa: E402
from app.main import app  # noqa: E402

PW = config.DEMO_PASSWORD
H = {"X-Requested-With": "wcs"}


@pytest.fixture(autouse=True)
def _clean():
    throttle._fails.clear()
    yield
    throttle._fails.clear()
    with db.engine.begin() as c:
        c.execute(delete(db.clinician_settings))
        c.execute(delete(db.clinician_group_settings))
        c.execute(delete(db.account).where(db.account.c.username.like("test-%")))


def client(username=None, password=PW):
    c = TestClient(app, base_url="https://testserver")
    c.__enter__()
    if username:
        r = c.post("/api/auth/login", json={"username": username, "password": password}, headers=H)
        assert r.status_code == 200, r.text
    return c


def patient_id(label):
    with db.engine.connect() as c:
        return str(c.execute(select(db.patient.c.id).where(db.patient.c.label == label)).scalar())


def last_audit(action):
    with db.engine.connect() as c:
        return c.execute(select(db.audit_log).where(db.audit_log.c.action == action).order_by(db.audit_log.c.id.desc())).mappings().first()


def test_requires_login():
    c = client()
    assert c.get("/api/overview").status_code == 401
    assert c.get(f"/api/patients/{patient_id('CR-01')}").status_code == 401


def test_cookie_flags():
    c = client()
    r = c.post("/api/auth/login", json={"username": "dr.levi", "password": PW}, headers=H)
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc and "secure" in sc


def test_bad_password_is_generic_and_audited():
    c = client()
    r = c.post("/api/auth/login", json={"username": "dr.levi", "password": "nope"}, headers=H)
    assert r.status_code == 401 and r.json()["detail"] == "Invalid username or password."
    r2 = c.post("/api/auth/login", json={"username": "no-such-user", "password": "nope"}, headers=H)
    assert r2.json()["detail"] == r.json()["detail"]
    assert last_audit("login_failed")["username"] == "no-such-user"


def test_throttle_after_repeated_failures():
    c = client()
    for _ in range(config.LOGIN_MAX_FAILURES):
        c.post("/api/auth/login", json={"username": "dr.katz", "password": "wrong"}, headers=H)
    assert c.post("/api/auth/login", json={"username": "dr.katz", "password": PW}, headers=H).status_code == 429


def test_overview_scoped_to_groups():
    katz = client("dr.katz").get("/api/overview").json()
    assert [g["name"] for g in katz["groups"]] == ["Insomnia program (CBT-I)"]
    assert all(p["label"].startswith("SL-") for g in katz["groups"] for p in g["patients"])
    levi = client("dr.levi").get("/api/overview").json()
    assert sorted(g["name"] for g in levi["groups"]) == ["Cardiac rehabilitation", "Long COVID clinic"]
    a = last_audit("view_overview")
    assert a["username"] == "dr.levi" and patient_id("CR-01") in a["detail"]["patient_ids"]


def test_patient_access_enforced_and_audited():
    katz = client("dr.katz")
    pid = patient_id("CR-01")
    assert katz.get(f"/api/patients/{pid}").status_code == 404
    a = last_audit("patient_access_denied")
    assert a["username"] == "dr.katz" and str(a["patient_id"]) == pid
    r = client("dr.levi").get(f"/api/patients/{pid}")
    assert r.status_code == 200
    a = last_audit("view_patient")
    assert a["username"] == "dr.levi" and str(a["patient_id"]) == pid


def test_admin_role_grants_no_patient_data():
    adm = client("admin", "admin-password-123")
    assert adm.get("/api/overview").json()["groups"] == []
    assert adm.get(f"/api/patients/{patient_id('SL-01')}").status_code == 404


def test_admin_endpoints_need_admin():
    assert client("dr.levi").get("/api/admin/accounts").status_code == 403
    assert client("admin", "admin-password-123").get("/api/admin/accounts").status_code == 200


def test_admin_creates_clinician_and_assigns_groups():
    adm = client("admin", "admin-password-123")
    groups = {g["name"]: g["id"] for g in adm.get("/api/admin/groups").json()}
    r = adm.post("/api/admin/accounts", headers=H, json={"username": "test-new", "display_name": "Test", "password": "short",
                                                          "group_ids": []})
    assert r.status_code == 400
    r = adm.post("/api/admin/accounts", headers=H, json={"username": "test-new", "display_name": "Test",
                                                          "password": "a-long-password-1", "group_ids": [groups["Long COVID clinic"]]})
    assert r.status_code == 201
    new = client("test-new", "a-long-password-1")
    assert [g["name"] for g in new.get("/api/overview").json()["groups"]] == ["Long COVID clinic"]
    adm.patch(f"/api/admin/accounts/{r.json()['id']}", headers=H, json={"is_active": False})
    assert new.get("/api/overview").status_code == 401  # sessions revoked


def test_csrf_header_required():
    c = client("dr.levi")
    assert c.post("/api/auth/logout").status_code == 403
    assert c.post("/api/auth/logout", headers={**H, "Origin": "https://evil.example"}).status_code == 403


def test_idle_timeout():
    c = client("dr.levi")
    assert c.get("/api/overview").status_code == 200
    with db.engine.begin() as conn:
        conn.execute(update(db.session).values(last_seen_at=datetime.now(timezone.utc) - timedelta(minutes=config.SESSION_IDLE_MINUTES + 1)))
    assert c.get("/api/overview").status_code == 401
    assert last_audit("session_expired")["detail"]["reason"] == "idle timeout"


def test_not_available_vs_missing():
    levi = client("dr.levi")
    d = levi.get(f"/api/patients/{patient_id('CR-05')}").json()  # Polar Pacer Pro: no Elixir sensors
    assert d["device"]["device_model"] == "Polar Pacer Pro"
    assert d["metrics"]["spo2"]["available"] is False and "Elixir" in d["metrics"]["spo2"]["na_reason"]
    missing_days = [x["date"] for x in d["days"] if x["status"] == "missing"]
    assert missing_days, "seed should contain gaps"
    hrv = {p["date"]: p for p in d["metrics"]["hrv"]["series"]}
    assert all(hrv[m]["value"] is None and hrv[m]["state"] == "missing" for m in missing_days)


def test_settings_validation_and_effect():
    c = client("dr.katz")
    bad = c.put("/api/settings", headers=H, json={**c.get("/api/settings").json()["mine"], "overview_metrics": ["nope"]})
    assert bad.status_code == 400
    s = c.get("/api/settings").json()["mine"]
    s["overview_metrics"] = ["sleep_duration", "sleep_efficiency"]
    s["flag_rules"] = [{"id": "r1", "kind": "missing", "min_days": 1, "window_days": 30}]
    assert c.put("/api/settings", headers=H, json=s).status_code == 200
    ov = c.get("/api/overview").json()
    g = ov["groups"][0]
    assert g["settings"]["overview_metrics"] == ["sleep_duration", "sleep_efficiency"]
    assert any(p["flags"] for p in g["patients"])
    # per-group override wins
    assert c.put(f"/api/settings/groups/{g['id']}", headers=H, json={"overview_metrics": ["steps"]}).status_code == 200
    assert c.get("/api/overview").json()["groups"][0]["settings"]["overview_metrics"] == ["steps"]
    # cannot override a group you are not assigned to
    with db.engine.connect() as conn:
        other = conn.execute(select(db.program_group.c.id).where(db.program_group.c.name == "Cardiac rehabilitation")).scalar()
    assert c.put(f"/api/settings/groups/{other}", headers=H, json={"default_range_days": 7}).status_code == 404
