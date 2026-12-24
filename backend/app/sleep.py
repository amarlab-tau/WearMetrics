"""Sleep stages: the night's timeline (hypnogram), its statistics, and synthetic timelines for demo data.

Interruptions are counted like Polar Flow shows them: every awakening between falling asleep and the
final awakening, whatever its length. Awakenings longer than 5 minutes (Open Wearables' definition of
interruptions_count) are reported separately as long_interruptions.
"""
import random
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import insert, select

from . import db

ASLEEP = {"light", "deep", "rem", "sleeping"}
INTERRUPTION_MIN = 5


def _minutes(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 60


def merge(intervals: List[Tuple[str, datetime, datetime]]) -> List[Tuple[str, datetime, datetime]]:
    """Sorted, with touching intervals of the same stage joined."""
    out: List[Tuple[str, datetime, datetime]] = []
    for st, a, b in sorted(intervals, key=lambda x: x[1]):
        if b <= a:
            continue
        if out and out[-1][0] == st and a <= out[-1][2] + timedelta(seconds=1):
            out[-1] = (st, out[-1][1], max(out[-1][2], b))
        else:
            out.append((st, a, b))
    return out


def stats(intervals: List[Tuple[str, datetime, datetime]], in_bed_start: Optional[datetime] = None) -> dict:
    """Minutes per stage, interruptions (every awakening inside the sleep), long ones (> 5 min), the longest,
    time to fall asleep, sleep span, and efficiency (time asleep / time in bed, calculated by this app)."""
    iv = merge(intervals)
    totals: Dict[str, float] = defaultdict(float)
    for st, a, b in iv:
        totals[st] += _minutes(a, b)
    asleep = [x for x in iv if x[0] in ASLEEP]
    if not asleep:
        return {"minutes": {k: round(v) for k, v in totals.items()}, "interruptions": None, "long_interruptions": None,
                "longest_awake_min": None, "latency_min": None, "asleep_from": None, "asleep_until": None,
                "efficiency_pct": None, "awakenings": []}
    first, last = asleep[0][1], asleep[-1][2]
    inside = [(a, b) for st, a, b in iv if st == "awake" and a >= first and b <= last]
    start = in_bed_start or iv[0][1]
    in_bed = _minutes(start, iv[-1][2])
    asleep_min = sum(v for k, v in totals.items() if k in ASLEEP)
    return {"minutes": {k: round(v) for k, v in totals.items()},
            "interruptions": len(inside),
            "long_interruptions": sum(1 for a, b in inside if _minutes(a, b) > INTERRUPTION_MIN),
            "longest_awake_min": round(max((_minutes(a, b) for a, b in inside), default=0), 1),
            "latency_min": round(_minutes(start, first)), "asleep_from": first.isoformat(), "asleep_until": last.isoformat(),
            "efficiency_pct": round(100 * asleep_min / in_bed) if in_bed > 0 else None,
            "awakenings": [{"start": a.isoformat(), "end": b.isoformat(), "minutes": round(_minutes(a, b), 1)} for a, b in inside]}


def synth_hypnogram(start: datetime, end: datetime, deep: float, light: float, rem: float, awake: float,
                    seed: str) -> List[Tuple[str, datetime, datetime]]:
    """A plausible stage timeline matching the given totals (demo data only): ~90-minute cycles, more deep
    sleep early and more REM late, a few awakenings, a short time to fall asleep and a final awakening."""
    r = random.Random(seed)
    asleep_total = deep + light + rem
    n = max(3, round(asleep_total / 90))
    segs: List[Tuple[str, float]] = [("awake", r.uniform(0.15, 0.3))]
    breaks = set(r.sample(range(1, n), k=min(n - 1, r.randint(1, 3))))
    for i in range(n):
        f = i / (n - 1)
        segs += [("light", r.uniform(0.8, 1.2)), ("deep", (1 - f) ** 1.5 + 0.05), ("light", r.uniform(0.5, 1.0)),
                 ("rem", 0.3 + f)]
        if i in breaks:
            segs.append(("awake", r.uniform(0.15, 0.4)))
    segs.append(("awake", r.uniform(0.05, 0.15)))
    target = {"deep": deep, "light": light, "rem": rem, "awake": awake}
    weight = defaultdict(float)
    for st, w in segs:
        weight[st] += w
    mins = [(st, w / weight[st] * target[st]) for st, w in segs if target.get(st)]
    span = _minutes(start, end)
    factor = span / sum(m for _, m in mins) if mins else 1
    out, t = [], start
    for st, m in mins:
        b = t + timedelta(minutes=m * factor)
        out.append((st, t, b))
        t = b
    if out:
        out[-1] = (out[-1][0], out[-1][1], end)
    return merge(out)


def load(conn, record_id) -> List[Tuple[str, datetime, datetime]]:
    t = db.sleep_stage_interval
    return [(r.stage, r.start_time, r.end_time) for r in
            conn.execute(select(t).where(t.c.record_id == record_id).order_by(t.c.start_time))]


def store(conn, record_id, intervals: List[Tuple[str, datetime, datetime]]) -> int:
    rows = [{"record_id": record_id, "stage": st, "start_time": a, "end_time": b} for st, a, b in merge(intervals)]
    if rows:
        conn.execute(insert(db.sleep_stage_interval), rows)
    return len(rows)


def backfill_demo(conn) -> int:
    """Synthetic timelines for demo sleeps that have stage totals but no timeline (dev demo only)."""
    e, d, u, s = db.event_record, db.sleep_details, db.ow_user, db.data_source
    q = (select(e.c.id, e.c.start_datetime, e.c.end_datetime, d.c.sleep_deep_minutes, d.c.sleep_light_minutes,
                d.c.sleep_rem_minutes, d.c.sleep_awake_minutes)
         .join(d, d.c.record_id == e.c.id).join(s, s.c.id == e.c.data_source_id).join(u, u.c.id == s.c.user_id)
         .where(u.c.is_seed.is_(True), d.c.sleep_deep_minutes.is_not(None),
                ~select(db.sleep_stage_interval.c.record_id).where(db.sleep_stage_interval.c.record_id == e.c.id).exists()))
    n = 0
    for r in conn.execute(q).all():
        store(conn, r.id, synth_hypnogram(r.start_datetime, r.end_datetime, r.sleep_deep_minutes, r.sleep_light_minutes,
                                          r.sleep_rem_minutes, r.sleep_awake_minutes or 0, seed=f"hyp-{r.id}"))
        n += 1
    return n
