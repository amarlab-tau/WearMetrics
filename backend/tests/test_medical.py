"""Medical summary: date calculations, validation, change history, add-patient fields, periods."""
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, select

from app import db
from app.medical import age_from_year, bmi, days_in_program, period, surgery_days

from test_api import H, client  # noqa: E402

TODAY = date.today()


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with db.engine.begin() as c:
        ids = [r[0] for r in c.execute(select(db.patient.c.id).where(db.patient.c.label.like("MEDTEST-%")))]
        if ids:
            c.execute(delete(db.ow_user).where(db.ow_user.c.id.in_(ids)))


def _gid(c, name="Cardiac rehabilitation"):
    return next(g["id"] for g in c.get("/api/groups").json() if g["name"] == name)


def _new(c, **medical):
    r = c.post("/api/patients", headers=H, json={"study_code": "MEDTEST-01", "group_id": _gid(c), "device_provider": "polar", **medical})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ----------------------------------------------------------------------------- date calculations
def test_age_from_birth_year():
    assert age_from_year(1960, date(2026, 1, 1)) == 66 and age_from_year(1960, date(2026, 12, 31)) == 66
    assert age_from_year(None, TODAY) is None


def test_bmi():
    assert bmi(80, 180) == 24.7 and bmi(55.5, 162) == 21.1
    assert bmi(None, 180) is None and bmi(80, None) is None


def test_days_to_and_since_surgery():
    t = date(2026, 12, 16)
    assert surgery_days(date(2026, 12, 30), t) == {"days_to_surgery": 14, "days_since_surgery": None}
    assert surgery_days(t, t) == {"days_to_surgery": 0, "days_since_surgery": None}            # surgery today
    assert surgery_days(date(2026, 12, 15), t) == {"days_to_surgery": None, "days_since_surgery": 1}
    assert surgery_days(date(2026, 10, 17), t)["days_since_surgery"] == 60
    assert surgery_days(None, t) == {"days_to_surgery": None, "days_since_surgery": None}


def test_days_in_program():
    t = date(2026, 12, 16)
    assert days_in_program(t, t) == 0 and days_in_program(date(2026, 9, 17), t) == 90
    assert days_in_program(date(2026, 12, 20), t) is None and days_in_program(None, t) is None


def test_rolling_periods():
    end = date(2026, 12, 16)
    assert period("day", end) | {} == {"scope": "day", "start": "2026-12-16", "end": "2026-12-16", "days": 1,
                                       "prev_end": "2026-12-15", "next_end": "2026-12-17"}
    w = period("week", end)
    assert (w["start"], w["prev_end"], w["next_end"]) == ("2026-12-10", "2026-12-09", "2026-12-23")
    m = period("month", end)
    assert (m["start"], m["days"], m["prev_end"]) == ("2026-11-17", 30, "2026-11-16")
    assert period("month", date(2026, 3, 1))["start"] == "2026-01-31"                         # across February


# ------------------------------------------------------------------------------------------- API
def test_demo_patients_have_medical_fields_and_no_full_birth_date():
    c = client("dr.levi")
    pid = next(p["id"] for g in c.get("/api/overview").json()["groups"] for p in g["patients"] if p["label"] == "CR-01")
    s = c.get(f"/api/patients/{pid}/medical").json()["summary"]
    assert s["age"] and s["sex"] in ("female", "male", "other", "unknown") and s["bmi"] and s["surgery_date"]
    assert (s["days_to_surgery"] is None) != (s["days_since_surgery"] is None)
    assert s["days_in_program"] is not None
    with db.engine.connect() as conn:
        assert conn.execute(select(db.personal_record.c.birth_date).where(db.personal_record.c.birth_date.is_not(None))).first() is None
        cr = conn.execute(select(db.patient.c.surgery_date).where(db.patient.c.label.like("CR-%"))).scalars().all()
    assert len(cr) > 3 and min(cr) < TODAY < max(cr)                                            # varied: past and upcoming


def test_add_patient_with_medical_fields():
    c = client("dr.levi")
    surgery = TODAY + timedelta(days=12)
    pid = _new(c, birth_year=1961, sex="female", height_cm=164, weight_kg=71.5, surgery_type="Aortic valve replacement",
               surgery_date=surgery.isoformat(), clinical_notes="On warfarin.", program_join_date=(TODAY - timedelta(days=3)).isoformat())
    m = c.get(f"/api/patients/{pid}/medical").json()
    s = m["summary"]
    assert (s["age"], s["sex"], s["weight_kg"], s["bmi"]) == (TODAY.year - 1961, "female", 71.5, 26.6)
    assert s["days_to_surgery"] == 12 and s["days_in_program"] == 3
    assert {ch["field"] for ch in m["changes"]} >= {"birth_year", "sex", "height_cm", "surgery_date", "weight_kg"}
    assert all(ch["by"] == "dr.levi" for ch in m["changes"])


def test_edit_logs_who_changed_what():
    c = client("dr.levi")
    pid = _new(c, height_cm=170)
    r = c.put(f"/api/patients/{pid}/medical", headers=H, json={"height_cm": 172, "sex": "male", "surgery_type": "CABG"})
    assert r.status_code == 200 and set(r.json()["changed"]) == {"height_cm", "sex", "surgery_type"}
    same = c.put(f"/api/patients/{pid}/medical", headers=H, json={"height_cm": 172})
    assert same.json()["changed"] == []                                                       # unchanged: not logged
    cleared = c.put(f"/api/patients/{pid}/medical", headers=H, json={"surgery_type": None})
    assert cleared.json()["changed"] == ["surgery_type"] and cleared.json()["summary"]["surgery_type"] is None
    log = [(ch["field"], ch["old"], ch["new"], ch["by"]) for ch in cleared.json()["changes"]]
    assert ("height_cm", "170", "172", "dr.levi") in log and ("surgery_type", "CABG", None, "dr.levi") in log
    assert c.put(f"/api/patients/{pid}/medical", headers=H, json={"program_join_date": None}).json()["changed"] == []  # required


def test_weight_history_and_bmi():
    c = client("dr.levi")
    pid = _new(c, height_cm=180, weight_kg=90, weight_measured_on=(TODAY - timedelta(days=30)).isoformat())
    r = c.post(f"/api/patients/{pid}/weights", headers=H, json={"weight_kg": 86.4})
    assert r.status_code == 201
    m = r.json()
    assert [w["weight_kg"] for w in m["weights"]] == [86.4, 90.0] and m["summary"]["bmi"] == 26.7
    old = c.post(f"/api/patients/{pid}/weights", headers=H, json={"weight_kg": 95, "measured_on": (TODAY - timedelta(days=60)).isoformat()})
    assert old.json()["summary"]["weight_kg"] == 86.4                                          # an older entry is history


@pytest.mark.parametrize("body", [
    {"height_cm": 50}, {"height_cm": 260}, {"birth_year": 1850}, {"birth_year": TODAY.year + 1},
    {"surgery_date": "2099-01-01"}, {"surgery_date": "1990-01-01"}, {"program_join_date": "2099-01-01"},
    {"sex": "x"}, {"clinical_notes": "x" * 1001}, {"national_id": "123"},
])
def test_medical_validation(body):
    c = client("dr.levi")
    pid = _new(c)
    r = c.put(f"/api/patients/{pid}/medical", headers=H, json=body)
    assert r.status_code == 400, body


@pytest.mark.parametrize("body", [{"weight_kg": 10}, {"weight_kg": 500}, {"weight_kg": 70, "measured_on": "2099-01-01"}])
def test_weight_validation(body):
    c = client("dr.levi")
    pid = _new(c)
    assert c.post(f"/api/patients/{pid}/weights", headers=H, json=body).status_code == 400


def test_add_patient_rejects_bad_medical_values():
    c = client("dr.levi")
    for extra in ({"weight_kg": 900}, {"height_cm": 20}, {"birth_year": 1700}, {"date_of_birth": "1960-05-01"}):
        r = c.post("/api/patients", headers=H, json={"study_code": "MEDTEST-09", "group_id": _gid(c), "device_provider": "polar", **extra})
        assert r.status_code == 400, extra


def test_medical_access_is_scoped():
    levi_pid = _new(client("dr.levi"))
    katz = client("dr.katz")
    assert katz.get(f"/api/patients/{levi_pid}/medical").status_code == 404
    assert katz.put(f"/api/patients/{levi_pid}/medical", headers=H, json={"height_cm": 170}).status_code == 404
    assert katz.post(f"/api/patients/{levi_pid}/weights", headers=H, json={"weight_kg": 70}).status_code == 404


def test_patient_page_period_and_flags_in_period():
    c = client("dr.levi")
    pid = next(p["id"] for g in c.get("/api/overview").json()["groups"] for p in g["patients"] if p["label"] == "CR-01")
    d = c.get(f"/api/patients/{pid}", params={"scope": "week"}).json()
    per = d["period"]
    assert per["scope"] == "week" and per["end"] == d["as_of"] and per["days"] == 7
    assert date.fromisoformat(per["end"]) - date.fromisoformat(per["start"]) == timedelta(days=6)
    for r in d["rules"]:
        assert all(per["start"] <= x <= per["end"] for x in r["period_dates"])
        assert set(r["period_dates"]) <= set(r["fired_dates"])
    end = (date.fromisoformat(d["as_of"]) - timedelta(days=20)).isoformat()
    m = c.get(f"/api/patients/{pid}", params={"scope": "month", "end": end}).json()["period"]
    assert m["end"] == end and m["days"] == 30
    future = c.get(f"/api/patients/{pid}", params={"scope": "day", "end": "2099-01-01"}).json()["period"]
    assert future["end"] == d["as_of"]                                                         # clamped to the last day
    assert c.get(f"/api/patients/{pid}", params={"scope": "year"}).status_code == 400
    assert d["medical"]["summary"]["age"] == d["patient"]["age"]
