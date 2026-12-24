"""Read side of app.provider_capability, plus the start-up sync from capability_data.py."""
from sqlalchemy import and_, delete, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from . import db
from .capability_data import ROWS

COLUMNS = ["available", "unit", "stored_unit", "granularity", "vendor_endpoint", "vendor_field", "ow_target",
           "algorithm_owner", "algorithm_label", "na_reason", "note", "source_url", "verification", "verified_on",
           "in_demo"]


def sync(conn) -> int:
    """Make the table equal to capability_data.ROWS (reference data, not patient data)."""
    keys = [(r["provider"], r["device_model"], r["metric"]) for r in ROWS]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate (provider, device_model, metric) in capability_data.ROWS")
    t = db.provider_capability
    for r in ROWS:
        stmt = pg_insert(t).values(**r)
        conn.execute(stmt.on_conflict_do_update(constraint="uq_provider_capability",
                                                set_={c: stmt.excluded[c] for c in COLUMNS}))
    conn.execute(delete(t).where(tuple_(t.c.provider, t.c.device_model, t.c.metric).not_in(keys)))
    return len(ROWS)


def for_device(conn, provider: str, device_model: str) -> dict:
    """metric -> capability row for this provider/model. A model-specific row overrides the '*' row."""
    t = db.provider_capability
    rows = conn.execute(select(t).where(and_(t.c.provider == provider, t.c.device_model.in_([device_model, "*"])))).mappings()
    out = {}
    for r in sorted(rows, key=lambda r: r["device_model"] != "*"):  # '*' first, model rows override
        out[r["metric"]] = dict(r)
    return out


def all_rows(conn) -> list:
    t = db.provider_capability
    return [dict(r) for r in conn.execute(select(t).order_by(t.c.provider, t.c.metric, t.c.device_model)).mappings()]
