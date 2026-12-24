"""Week / month summaries: totals, averages that skip low-wear days, change vs the previous period."""
import pytest

from app.period_summary import aggregate, cards, change

from test_api import client  # noqa: E402
from test_open_wearables import D1, D2, D3, TODAY, _connect_and_sync, _cleanup, _new_patient, ow  # noqa: E402,F401


def day(status, **kw):
    return {"status": status, **kw}


WEEK = [day("ok", steps=8000, hr_mean=70), day("ok", steps=10000, hr_mean=74), day("low_wear", steps=2000, hr_mean=90),
        day("missing"), day("ok", steps=6000, hr_mean=66), day("missing"), day("ok", steps=None, hr_mean=None)]


# ------------------------------------------------------------------------------------- aggregation
def test_total_adds_every_day_with_a_value():
    a = aggregate(WEEK, "steps")
    assert a["total"] == 26000                    # includes the low-wear day: those steps were walked
    assert a["days_with_data"] == 4 and a["days"] == 7


def test_average_skips_low_wear_and_missing_days():
    a = aggregate(WEEK, "steps")
    assert a["avg"] == 8000 and a["days_averaged"] == 3          # (8000 + 10000 + 6000) / 3; low-wear 2000 left out
    assert aggregate(WEEK, "hr_mean")["avg"] == 70                # (70 + 74 + 66) / 3
    assert aggregate(WEEK, "hr_mean")["total"] is None            # not additive


def test_no_good_days_no_average():
    a = aggregate([day("low_wear", steps=500), day("missing")], "steps")
    assert a["avg"] is None and a["total"] == 500 and a["days_with_data"] == 1


def test_single_day_is_a_value_not_a_total():
    a = aggregate([day("ok", steps=4321)], "steps")
    assert a["value"] == 4321 and a["total"] is None


def test_change_vs_previous_period():
    assert change(8640, 8000) == {"abs": 640, "pct": 8}           # "+8% vs last week"
    assert change(62, 65) == {"abs": -3, "pct": -5}
    assert change(None, 8000) is None and change(8000, None) is None
    assert change(10, 0) == {"abs": 10, "pct": None}


def test_cards_compare_daily_averages():
    prev = [day("ok", steps=7000), day("ok", steps=9000), day("low_wear", steps=100)]   # avg 8000
    c = cards(WEEK, prev)
    assert c["steps"]["change"] == {"abs": 0.0, "pct": 0}
    c2 = cards([day("ok", steps=8640)] * 7, prev)
    assert c2["steps"]["change"]["pct"] == 8
    assert "change" not in c2["hours_pct"]                        # derived share, not a raw measurement
    assert cards([day("ok", steps=1)], prev)["steps"].get("change") is None   # Day view: no change shown


def test_period_extremes():
    c = cards([day("ok", hr_min=55, hr_max=120), day("low_wear", hr_min=48, hr_max=150), day("missing")], None)
    assert c["hr_min"]["lowest"] == 48 and c["hr_max"]["highest"] == 150


# -------------------------------------------------------------------------------------------- API
def test_summary_week_for_real_patient(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    r = c.get(f"/api/patients/{p['id']}/summary", params={"scope": "week"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["period"]["days"] == 7 and len(s["days"]) == 7 and s["period"]["end"] == TODAY.isoformat()
    k = s["cards"]
    assert k["steps"]["total"] == 8123 and k["steps"]["days_with_data"] == 1 and k["steps"]["source"]
    assert k["hr_min"]["lowest"] == 60 and k["hr_max"]["highest"] == 66
    assert k["hr_mean"]["source"].startswith("Calculated by this app")
    assert "calculated by this app" in k["rhr_app"]["label"].lower() and k["rhr_app"]["device"]["label"]
    assert k["workouts"]["total"] == 1 and k["workout_min"]["total"] == 45
    assert [w["type"] for w in s["workouts"]] == ["running"]
    by_day = {d["date"]: d for d in s["days"]}
    assert by_day[D1.isoformat()]["status"] == "missing" and by_day[D1.isoformat()]["steps"] is None   # gap, not 0
    assert by_day[D2.isoformat()]["status"] == "low_wear"
    assert k["steps"]["avg"] == 8123                              # D3 is a good-wear day
    assert k["hr_mean"]["days_averaged"] < k["hr_mean"]["days_with_data"]   # low-wear D2 left out of the average


def test_summary_day_and_month(ow):
    c = client("dr.katz")
    p = _new_patient(c)
    _connect_and_sync(c, ow, p["id"])
    d = c.get(f"/api/patients/{p['id']}/summary", params={"scope": "day", "end": D3.isoformat()}).json()
    assert d["cards"]["steps"]["value"] == 8123 and d["cards"]["sleep_min"]["value"] == 420
    assert d["days"][0]["sleep_start"] and d["cards"]["hr_max"]["value"] == 66
    m = c.get(f"/api/patients/{p['id']}/summary", params={"scope": "month"}).json()
    assert m["period"]["days"] == 30 and len(m["days"]) == 30
    assert m["previous"] is None                                  # no earlier data to compare with


def test_summary_demo_patient_and_access():
    c = client("dr.levi")
    pid = next(p["id"] for g in c.get("/api/overview").json()["groups"] for p in g["patients"] if p["label"] == "CR-01")
    s = c.get(f"/api/patients/{pid}/summary", params={"scope": "week"}).json()
    assert s["previous"] and s["cards"]["steps"]["avg"] is not None
    assert s["cards"]["steps"]["change"] is not None                # demo data has a previous week
    assert s["cards"]["workouts"]["why_missing"]                    # not in demo data, said so
    assert s["cards"]["hr_min"]["why_missing"]                      # no continuous HR in the demo
    assert client("dr.katz").get(f"/api/patients/{pid}/summary").status_code == 404
    assert c.get(f"/api/patients/{pid}/summary", params={"scope": "year"}).status_code == 400
