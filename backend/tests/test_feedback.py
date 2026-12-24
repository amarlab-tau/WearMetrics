"""Care team (contact list) and clinician feedback: validation, access, edit window, history, audit."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select, update

from app import db

from test_api import H, client  # noqa: E402


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with db.engine.begin() as c:
        ids = [r[0] for r in c.execute(select(db.patient.c.id).where(db.patient.c.label.like("FBTEST-%")))]
        if ids:
            c.execute(delete(db.ow_user).where(db.ow_user.c.id.in_(ids)))


def _new(c):
    gid = next(g["id"] for g in c.get("/api/groups").json() if g["name"] == "Cardiac rehabilitation")
    r = c.post("/api/patients", headers=H, json={"study_code": "FBTEST-01", "group_id": gid, "device_provider": "polar"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_care_team_contacts_add_edit_remove():
    c = client("dr.levi")
    pid = _new(c)
    v = c.get(f"/api/patients/{pid}/feedback").json()
    assert v["care_team"] == [] and v["notes"] == []
    assert {"dietitian", "physical_therapist", "physiologist", "nutritionist", "other"} <= {p["key"] for p in v["professions"]}

    r = c.post(f"/api/patients/{pid}/care-team", headers=H, json={"profession": "dietitian", "name": "  Noa  Cohen ", "contact": "ext 4410"})
    assert r.status_code == 201, r.text
    m = r.json()["care_team"][0]
    assert (m["name"], m["profession_label"], m["contact"]) == ("Noa Cohen", "Dietitian", "ext 4410")

    r = c.post(f"/api/patients/{pid}/care-team", headers=H, json={"profession": "other", "name": "R. Tal"})
    assert r.status_code == 400 and "profession_other" in r.json()["detail"]["errors"]
    r = c.post(f"/api/patients/{pid}/care-team", headers=H, json={"profession": "other", "profession_other": "Occupational therapist", "name": "R. Tal"})
    assert any(x["profession_label"] == "Occupational therapist" for x in r.json()["care_team"])
    r = c.post(f"/api/patients/{pid}/care-team", headers=H, json={"profession": "astrologer", "name": "X"})
    assert r.status_code == 400 and "profession" in r.json()["detail"]["errors"]

    r = c.put(f"/api/patients/{pid}/care-team/{m['id']}", headers=H, json={"profession": "nutritionist", "name": "Noa Cohen"})
    assert next(x for x in r.json()["care_team"] if x["id"] == m["id"])["profession_label"] == "Nutritionist"
    r = c.delete(f"/api/patients/{pid}/care-team/{m['id']}", headers=H)
    assert next(x for x in r.json()["care_team"] if x["id"] == m["id"])["removed"] is True     # kept, marked removed
    assert c.delete(f"/api/patients/{pid}/care-team/{m['id']}", headers=H).status_code == 404


def test_feedback_note_on_behalf_of_member_date_defaults_to_now_and_can_be_set():
    c = client("dr.levi")
    pid = _new(c)
    mid = c.post(f"/api/patients/{pid}/care-team", headers=H, json={"profession": "physical_therapist", "name": "D. Mor"}).json()["care_team"][0]["id"]
    before = datetime.now(timezone.utc)
    r = c.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "Walked 20 min without symptoms.\nIncrease to 25 min.", "member_id": mid})
    assert r.status_code == 201, r.text
    n = r.json()["notes"][0]
    assert n["body"] == "Walked 20 min without symptoms.\nIncrease to 25 min."            # line breaks kept
    assert n["member"]["name"] == "D. Mor" and n["mine"] and n["can_change"] and n["author"]
    assert abs(datetime.fromisoformat(n["noted_at"]) - before) < timedelta(minutes=1)      # automatic: now

    r = c.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "phone call last week", "noted_at": "2026-12-14T09:30:00+02:00"})
    notes = r.json()["notes"]
    old = next(x for x in notes if x["body"] == "phone call last week")
    assert datetime.fromisoformat(old["noted_at"]) == datetime(2026, 12, 14, 7, 30, tzinfo=timezone.utc)
    assert notes[-1]["id"] == old["id"]                                                     # sorted by its date, newest first

    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    r = c.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "x", "noted_at": future})
    assert r.status_code == 400 and "noted_at" in r.json()["detail"]["errors"]
    assert c.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "   "}).status_code == 400
    assert c.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "x" * 5001}).status_code == 400
    r = c.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "x", "member_id": 999999})
    assert r.status_code == 400 and "member_id" in r.json()["detail"]["errors"]

    # editing the text without sending a date keeps the date; changing the date is kept in history
    r = c.put(f"/api/patients/{pid}/feedback/{old['id']}", headers=H, json={"body": "phone call last week (Mon)"})
    e = next(x for x in r.json()["notes"] if x["id"] == old["id"])
    assert e["noted_at"] == old["noted_at"]
    r = c.put(f"/api/patients/{pid}/feedback/{old['id']}", headers=H, json={"body": e["body"], "noted_at": "2026-12-15T09:30:00+02:00"})
    e = next(x for x in r.json()["notes"] if x["id"] == old["id"])
    assert e["noted_at"].startswith("2026-12-15") and e["revisions"][0]["noted_at"] == old["noted_at"]


def test_edit_keeps_history_delete_is_soft_and_only_author_within_window():
    levi = client("dr.levi")
    pid = _new(levi)
    nid = levi.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "First version"}).json()["notes"][0]["id"]
    r = levi.put(f"/api/patients/{pid}/feedback/{nid}", headers=H, json={"body": "Second version"})
    n = r.json()["notes"][0]
    assert n["body"] == "Second version" and n["updated_at"] and n["revisions"][0]["body"] == "First version"

    # another clinician in the same group can read but not change it
    with db.engine.begin() as conn:
        gid = conn.execute(select(db.patient.c.group_id).where(db.patient.c.id == pid)).scalar()
        others = [a for (a,) in conn.execute(select(db.account_group.c.account_id).where(db.account_group.c.group_id == gid))]
        uname = conn.execute(select(db.account.c.username).where(db.account.c.id.in_(others), db.account.c.username != "dr.levi")).scalar()
    if uname:
        o = client(uname)
        seen = o.get(f"/api/patients/{pid}/feedback").json()["notes"][0]
        assert seen["body"] == "Second version" and not seen["mine"] and not seen["can_change"]
        assert o.put(f"/api/patients/{pid}/feedback/{nid}", headers=H, json={"body": "hijack"}).status_code == 403
        assert o.delete(f"/api/patients/{pid}/feedback/{nid}", headers=H).status_code == 403

    # after 24 h the author can no longer change it
    with db.engine.begin() as conn:
        conn.execute(update(db.clinician_feedback).where(db.clinician_feedback.c.id == nid)
                     .values(created_at=datetime.now(timezone.utc) - timedelta(hours=25)))
    assert levi.put(f"/api/patients/{pid}/feedback/{nid}", headers=H, json={"body": "late"}).status_code == 409
    assert levi.get(f"/api/patients/{pid}/feedback").json()["notes"][0]["can_change"] is False

    nid2 = levi.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "to delete"}).json()["notes"][0]["id"]
    r = levi.delete(f"/api/patients/{pid}/feedback/{nid2}", headers=H)
    assert all(x["id"] != nid2 for x in r.json()["notes"])
    with db.engine.connect() as conn:
        assert conn.execute(select(db.clinician_feedback.c.deleted_at).where(db.clinician_feedback.c.id == nid2)).scalar()


def test_feedback_scoped_to_group_and_audit_has_no_text():
    pid = _new(client("dr.levi"))
    outsider = client("dr.benari")
    if outsider.get(f"/api/patients/{pid}/medical").status_code == 404:       # not in the group
        assert outsider.get(f"/api/patients/{pid}/feedback").status_code == 404
        assert outsider.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "x"}).status_code == 404
        assert outsider.post(f"/api/patients/{pid}/care-team", headers=H, json={"profession": "nurse", "name": "x"}).status_code == 404
    c = client("dr.levi")
    c.post(f"/api/patients/{pid}/feedback", headers=H, json={"body": "SECRET-NOTE-TEXT"})
    with db.engine.connect() as conn:
        rows = conn.execute(select(db.audit_log.c.detail).where(db.audit_log.c.action == "feedback_added",
                                                                db.audit_log.c.patient_id == pid)).scalars().all()
    assert rows and all("SECRET" not in str(d) for d in rows)


def test_csrf_header_required():
    c = client("dr.levi")
    pid = _new(c)
    assert c.post(f"/api/patients/{pid}/feedback", json={"body": "x"}).status_code in (401, 403)
