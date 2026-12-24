"""Sleep stage timeline: statistics (interruptions, totals, latency) and synthetic demo timelines."""
from datetime import datetime, timedelta, timezone

from app.sleep import merge, stats, synth_hypnogram

from test_api import client  # noqa: E402

T = datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)


def seq(*parts):
    out, t = [], T
    for st, m in parts:
        out.append((st, t, t + timedelta(minutes=m)))
        t += timedelta(minutes=m)
    return out


def test_interruptions_are_every_awakening_inside_the_sleep():
    night = seq(("awake", 20), ("light", 60), ("awake", 3), ("deep", 50), ("awake", 12), ("rem", 40), ("light", 30),
                ("awake", 6), ("light", 60), ("awake", 15))
    s = stats(night)
    assert s["interruptions"] == 3                      # 3, 12 and 6 min (like Polar Flow); not before/after the sleep
    assert s["long_interruptions"] == 2 and s["longest_awake_min"] == 12      # > 5 min: Open Wearables' definition
    assert [a["minutes"] for a in s["awakenings"]] == [3, 12, 6]
    assert s["efficiency_pct"] == round(100 * 240 / 296)                      # asleep / in bed
    assert s["latency_min"] == 20
    assert s["minutes"] == {"awake": 56, "light": 150, "deep": 50, "rem": 40}
    assert s["asleep_from"] == (T + timedelta(minutes=20)).isoformat()


def test_touching_awake_intervals_are_one_awakening():
    night = seq(("light", 60), ("awake", 3), ("awake", 4), ("deep", 30))
    assert len(merge(night)) == 3 and stats(night)["interruptions"] == 1 and stats(night)["longest_awake_min"] == 7


def test_no_sleep_stage_means_no_interruption_count():
    assert stats(seq(("awake", 30), ("in_bed", 20)))["interruptions"] is None


def test_synthetic_timeline_matches_totals_and_fills_the_night():
    end = T + timedelta(minutes=480)
    tl = synth_hypnogram(T, end, deep=80, light=230, rem=100, awake=70, seed="x")
    assert tl[0][1] == T and tl[-1][2] == end and tl[0][0] == "awake" and tl[-1][0] == "awake"
    m = stats(tl)["minutes"]
    assert abs(m["deep"] - 80) <= 2 and abs(m["rem"] - 100) <= 2 and abs(m["light"] - 230) <= 2 and abs(m["awake"] - 70) <= 2
    first_half = sum((b - a).total_seconds() for st, a, b in tl if st == "deep" and a < T + timedelta(minutes=240))
    assert first_half > sum((b - a).total_seconds() for st, a, b in tl if st == "deep") / 2   # deep sleep early in the night
    assert synth_hypnogram(T, end, 80, 230, 100, 70, seed="x") == tl                           # deterministic


def test_day_and_summary_include_stages_for_demo_patient():
    c = client("dr.levi")
    pid = next(p["id"] for g in c.get("/api/overview").json()["groups"] for p in g["patients"] if p["label"] == "CR-01")
    s = c.get(f"/api/patients/{pid}/summary", params={"scope": "week"}).json()
    nights = [d for d in s["days"] if d["sleep_deep"] is not None]
    assert nights and all(d["sleep_interruptions"] is not None for d in nights)
    assert s["cards"]["sleep_deep"]["avg"] and s["cards"]["sleep_interruptions"]["source"].startswith("Counted by this app")
    day = nights[-1]["date"]
    d = c.get(f"/api/patients/{pid}/day", params={"day": day}).json()
    ms = d["main_sleep"]
    assert ms["timeline"] and ms["stats"]["interruptions"] is not None and "record_id" not in ms
    assert ms["stats"]["interruptions"] >= ms["stats"]["long_interruptions"] and ms["stats"]["efficiency_pct"]
    assert ms["previous"] and ms["previous"]["stats"] and "timeline" not in ms["previous"]   # comparison night, no series
