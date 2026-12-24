"""Overview filters (server-side) and saved filter sets."""
from urllib.parse import urlencode

import pytest
from sqlalchemy import delete

from app import db
from app.filters import OverviewFilter, matches, wear_pct

from test_api import H, client  # noqa: E402


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with db.engine.begin() as c:
        c.execute(delete(db.saved_filter))


ROW = {"flags": ["hrv_drop"], "device_provider": "polar", "connection_status": "connected", "wear_pct": 72.0,
       "attrs": {"sex": "female", "age": 58, "weight_kg": 70.0, "bmi": 25.1, "days_to_surgery": None,
                 "days_since_surgery": 20, "days_in_program": 45}}


def f(**kw):
    return OverviewFilter(**kw)


# --------------------------------------------------------------------------------- combinations
def test_no_filter_matches_everything():
    assert not f().active and matches(ROW, f())


def test_and_across_filters_or_within_one():
    assert matches(ROW, f(sex="female,other", provider="polar"))
    assert not matches(ROW, f(sex="female", provider="whoop"))                 # AND: provider fails
    assert matches(ROW, f(sex="male,female"))                                  # OR inside one filter
    assert matches(ROW, f(sex="female", age_min=50, age_max=60, bmi_max=26, status="connected"))
    assert not matches(ROW, f(sex="female", age_min=50, age_max=55))


def test_flag_filters():
    assert matches(ROW, f(flag="any")) and not matches({**ROW, "flags": []}, f(flag="any"))
    assert matches(ROW, f(flag="rhr_rise,hrv_drop")) and not matches(ROW, f(flag="rhr_rise"))


def test_ranges_exclude_unknown_values():
    assert matches(ROW, f(dss_min=14, dss_max=30)) and not matches(ROW, f(dss_min=21))
    assert not matches(ROW, f(dts_min=0))                                      # no upcoming surgery
    assert not matches({**ROW, "attrs": {**ROW["attrs"], "age": None}}, f(age_min=18))
    assert matches(ROW, f(dip_min=30, dip_max=60, weight_min=60, weight_max=80))


def test_wear_filter():
    assert matches(ROW, f(wear_below=80)) and not matches(ROW, f(wear_below=70))
    assert not matches({**ROW, "wear_pct": None}, f(wear_below=80))            # no data: not "below"
    days = [{"wear_coverage": 1.0}] * 5 + [{"wear_coverage": 0.0}] * 2         # 2 days with no data
    assert wear_pct(days, 7) == pytest.approx(71.4) and wear_pct(days, 30) == pytest.approx(16.7)


@pytest.mark.parametrize("kw", [{"sex": "x"}, {"provider": "fitbit"}, {"status": "lost"}, {"age_min": 60, "age_max": 50},
                                {"wear_below": 0}, {"wear_below": 150}, {"wear_days": 14}, {"nope": 1}])
def test_invalid_filters(kw):
    with pytest.raises(Exception):
        OverviewFilter(**kw)


# ------------------------------------------------------------------------------------------- API
def _ov(c, **params):
    r = c.get("/api/overview?" + urlencode(params))
    assert r.status_code == 200, r.text
    return r.json()


def _all(ov):
    return [p for g in ov["groups"] for p in g["patients"] + g["awaiting"]]


def test_overview_filters_on_server():
    c = client("dr.levi")
    base = _ov(c)
    assert base["filter"] == {"active": False, "matched": base["filter"]["total"], "total": base["filter"]["total"], "wear_days": 7}
    fem = _ov(c, sex="female")
    assert fem["filter"]["active"] and 0 < fem["filter"]["matched"] < base["filter"]["total"]
    assert all(p["attrs"]["sex"] == "female" for p in _all(fem)) and len(_all(fem)) == fem["filter"]["matched"]
    both = _ov(c, sex="female", age_min=55)
    assert all(p["attrs"]["age"] >= 55 for p in _all(both)) and both["filter"]["matched"] <= fem["filter"]["matched"]
    flagged = _ov(c, flag="any")
    assert all(p.get("flags") for p in _all(flagged))
    upcoming = _ov(c, dts_min=0, dts_max=30)
    assert _all(upcoming) and all(0 <= p["attrs"]["days_to_surgery"] <= 30 for p in _all(upcoming))
    after = _ov(c, dss_min=1)
    assert _all(after) and all(p["attrs"]["days_since_surgery"] >= 1 for p in _all(after))
    polar = _ov(c, provider="polar", status="connected")
    assert all(p["device"]["provider"] == "polar" for p in _all(polar))
    low = _ov(c, wear_below=90, wear_days=30)
    assert all(p["wear_pct"] < 90 for p in _all(low))
    assert all(g["total_patients"] >= len(g["patients"]) for g in low["groups"])         # groups still listed


@pytest.mark.parametrize("q", ["sex=x", "age_min=60&age_max=50", "wear_days=14", "dts_min=soon", "provider=fitbit"])
def test_overview_bad_filters_are_400(q):
    assert client("dr.levi").get(f"/api/overview?{q}").status_code == 400


def test_saved_filters():
    levi, katz = client("dr.levi"), client("dr.katz")
    r = levi.post("/api/filters", headers=H, json={"name": "Surgery soon", "query": "dts_min=0&dts_max=14"})
    assert r.status_code == 201
    assert levi.post("/api/filters", headers=H, json={"name": "Surgery soon", "query": "flag=any"}).status_code == 409
    assert levi.post("/api/filters", headers=H, json={"name": "Bad", "query": "sex=x"}).status_code == 400
    assert levi.post("/api/filters", headers=H, json={"name": "Empty", "query": ""}).status_code == 400
    assert levi.post("/api/filters", headers=H, json={"name": "  ", "query": "flag=any"}).status_code == 400
    assert [x["name"] for x in levi.get("/api/filters").json()] == ["Surgery soon"]
    assert katz.get("/api/filters").json() == []                                           # per clinician
    fid = r.json()["id"]
    assert katz.delete(f"/api/filters/{fid}", headers=H).status_code == 404
    assert levi.delete(f"/api/filters/{fid}", headers=H).status_code == 204
    assert levi.get("/api/filters").json() == []
