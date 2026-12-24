"""Clinician-created groups and patients (POST /api/groups, POST /api/patients)."""
import pytest
from sqlalchemy import delete, select

from app import db
from app.catalog import PATIENT_PROVIDER_LABELS

from test_api import H, client  # noqa: E402


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with db.engine.begin() as c:
        ids = [r[0] for r in c.execute(select(db.patient.c.id).where(db.patient.c.label.like("TEST-%")))]
        if ids:
            c.execute(delete(db.ow_user).where(db.ow_user.c.id.in_(ids)))  # cascades to app.patient
        c.execute(delete(db.program_group).where(db.program_group.c.name.like("test %")))


def _group_id(c, name):
    return next(g["id"] for g in c.get("/api/groups").json() if g["name"] == name)


# ----------------------------------------------------------------------------------------- groups
def test_create_group_makes_creator_a_member():
    c = client("dr.katz")
    r = c.post("/api/groups", headers=H, json={"name": "test  Sleep apnoea", "description": "CPAP titration"})
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["name"] == "test Sleep apnoea" and g["patient_count"] == 0
    assert g["id"] in {x["id"] for x in c.get("/api/groups").json()}
    ov = next(x for x in c.get("/api/overview").json()["groups"] if x["id"] == g["id"])
    assert ov["patients"] == [] and ov["awaiting"] == []
    with db.engine.connect() as conn:
        row = conn.execute(select(db.program_group).where(db.program_group.c.id == g["id"])).mappings().one()
    assert row["created_by_clinician_id"] is not None and row["created_at"] is not None


def test_duplicate_group_name_is_409_for_same_clinician_only():
    katz, levi = client("dr.katz"), client("dr.levi")
    assert katz.post("/api/groups", headers=H, json={"name": "test Rehab B"}).status_code == 201
    dup = katz.post("/api/groups", headers=H, json={"name": "TEST rehab b"})  # case-insensitive
    assert dup.status_code == 409
    assert "name" in dup.json()["detail"]["errors"]
    # Another clinician may use the same name for their own group.
    assert levi.post("/api/groups", headers=H, json={"name": "test Rehab B"}).status_code == 201


def test_group_validation_is_400():
    c = client("dr.katz")
    for body in ({}, {"name": "   "}, {"name": "x" * 121}, {"name": "test ok", "description": "d" * 501}):
        r = c.post("/api/groups", headers=H, json=body)
        assert r.status_code == 400, body
        assert "errors" in r.json()["detail"]


def test_clinician_sees_only_own_groups():
    katz, levi = client("dr.katz"), client("dr.levi")
    gid = katz.post("/api/groups", headers=H, json={"name": "test Katz only"}).json()["id"]
    assert gid not in {g["id"] for g in levi.get("/api/groups").json()}
    assert gid not in {g["id"] for g in levi.get("/api/overview").json()["groups"]}
    assert {g["name"] for g in katz.get("/api/groups").json()} == {"Insomnia program (CBT-I)", "test Katz only"}


def test_admin_role_cannot_use_clinician_group_endpoint():
    adm = client("admin", "admin-password-123")
    assert adm.post("/api/groups", headers=H, json={"name": "test admin"}).status_code == 403


def test_create_requires_login():
    assert client().post("/api/groups", headers=H, json={"name": "test anon"}).status_code == 401
    assert client().post("/api/patients", headers=H, json={}).status_code == 401


# --------------------------------------------------------------------------------------- patients
def test_create_patient_not_connected_with_no_data():
    c = client("dr.katz")
    gid = _group_id(c, "Insomnia program (CBT-I)")
    r = c.post("/api/patients", headers=H, json={"study_code": "TEST-01", "group_id": gid, "device_provider": "oura"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["connection_status"] == "not_connected" and p["open_wearables_user_id"] is None
    # Overview: listed as awaiting connection, not among patients with (missing) data.
    g = next(x for x in c.get("/api/overview").json()["groups"] if x["id"] == gid)
    assert p["id"] in {a["id"] for a in g["awaiting"]}
    assert p["id"] not in {x["id"] for x in g["patients"]}
    # Patient page: no data at all, flagged as not connected.
    d = c.get(f"/api/patients/{p['id']}").json()
    assert d["connected"] is False and d["device"] is None and "days" not in d and "metrics" not in d
    assert d["patient"]["connection_status"] == "not_connected" and d["patient"]["device_label"] == "Oura"
    with db.engine.connect() as conn:
        row = conn.execute(select(db.patient).where(db.patient.c.id == p["id"])).mappings().one()
        assert row["created_by_clinician_id"] is not None
        assert conn.execute(select(db.ow_user.c.is_seed).where(db.ow_user.c.id == p["id"])).scalar() is False
        assert conn.execute(select(db.data_source).where(db.data_source.c.user_id == p["id"])).first() is None


def test_duplicate_study_code_in_group_is_409():
    c = client("dr.levi")
    cr, lc = _group_id(c, "Cardiac rehabilitation"), _group_id(c, "Long COVID clinic")
    ok = c.post("/api/patients", headers=H, json={"study_code": "TEST-02", "group_id": cr, "device_provider": "polar"})
    assert ok.status_code == 201
    dup = c.post("/api/patients", headers=H, json={"study_code": "test-02", "group_id": cr, "device_provider": "garmin"})
    assert dup.status_code == 409 and "study_code" in dup.json()["detail"]["errors"]
    # An existing fake-data patient's code also counts.
    assert c.post("/api/patients", headers=H, json={"study_code": "CR-01", "group_id": cr, "device_provider": "whoop"}).status_code == 409
    # The same code in a different group is allowed.
    assert c.post("/api/patients", headers=H, json={"study_code": "TEST-02", "group_id": lc, "device_provider": "polar"}).status_code == 201


def test_patient_in_group_not_member_is_403():
    katz, levi = client("dr.katz"), client("dr.levi")
    levi_group = _group_id(levi, "Cardiac rehabilitation")
    r = katz.post("/api/patients", headers=H, json={"study_code": "TEST-03", "group_id": levi_group, "device_provider": "whoop"})
    assert r.status_code == 403
    # A group id that does not exist gets the same answer (existence is not revealed).
    assert katz.post("/api/patients", headers=H, json={"study_code": "TEST-03", "group_id": 999999,
                                                        "device_provider": "whoop"}).status_code == 403


def test_invalid_provider_is_400():
    c = client("dr.katz")
    gid = _group_id(c, "Insomnia program (CBT-I)")
    r = c.post("/api/patients", headers=H, json={"study_code": "TEST-04", "group_id": gid, "device_provider": "fitbit"})
    assert r.status_code == 400 and "device_provider" in r.json()["detail"]["errors"]


def test_patient_validation_is_400():
    c = client("dr.katz")
    gid = _group_id(c, "Insomnia program (CBT-I)")
    base = {"study_code": "TEST-05", "group_id": gid, "device_provider": "garmin"}
    bad = [
        {k: v for k, v in base.items() if k != "study_code"},  # missing
        {**base, "study_code": "Jane Doe"},                     # spaces: looks like a name
        {**base, "study_code": "x" * 41},
        {**base, "enrolled_on": "2999-01-01"},
        {**base, "national_id": "123"},                         # identifying fields are refused
    ]
    for body in bad:
        r = c.post("/api/patients", headers=H, json=body)
        assert r.status_code == 400, body


def test_provider_lists_agree():
    assert tuple(PATIENT_PROVIDER_LABELS) == db.PATIENT_PROVIDERS


def test_seed_patients_are_connected():
    with db.engine.connect() as conn:
        rows = conn.execute(select(db.patient.c.connection_status, db.patient.c.device_provider)
                            .where(db.patient.c.label.notlike("TEST-%"))).all()
    assert rows and all(s == "connected" and p in ("whoop", "polar", "garmin") for s, p in rows)
