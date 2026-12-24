"""Fake data must only contain what the provider-capabilities table says each device returns."""
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

os.environ.setdefault("ADMIN_PASSWORD", "admin-password-123")
from app import config, db  # noqa: E402
from app.capabilities import for_device, sync  # noqa: E402
from app.derive import series_key  # noqa: E402
from app.feed import catch_up  # noqa: E402
from app.main import app  # noqa: E402

STAGE_COLS = ("sleep_deep_minutes", "sleep_light_minutes", "sleep_rem_minutes", "sleep_awake_minutes")
VERIFICATIONS = {"official_docs", "open_wearables", "unconfirmed", "this_app"}


def patients(conn):
    return conn.execute(
        select(db.patient.c.id, db.patient.c.label, db.data_source.c.id.label("ds"), db.data_source.c.provider,
               db.data_source.c.device_model)
        .join(db.data_source, db.data_source.c.user_id == db.patient.c.id)).mappings().all()


def present_targets(conn, p) -> set:
    """Every capability target that has at least one stored value for this patient."""
    comp_targets = {r[0] for r in conn.execute(select(db.provider_capability.c.ow_target).where(
        db.provider_capability.c.ow_target.like("health_score_component:%")))}
    out = set()
    q = (select(db.series_type_definition.c.code, db.series_sample.c.window_seconds).distinct()
         .join(db.series_type_definition, db.series_type_definition.c.id == db.series_sample.c.series_type_definition_id)
         .where(db.series_sample.c.data_source_id == p["ds"]))
    out |= {series_key(code, w) for code, w in conn.execute(q)}
    for cat, comps in conn.execute(select(db.health_score.c.category, db.health_score.c.components)
                                   .where(db.health_score.c.user_id == p["id"])):
        out.add(f"health_score:{cat}")
        for k in (comps or {}):
            if f"health_score_component:{cat}:{k}" in comp_targets:  # components that are metrics somewhere
                out.add(f"health_score_component:{cat}:{k}")
    q = (select(db.sleep_details).join(db.event_record, db.event_record.c.id == db.sleep_details.c.record_id)
         .where(db.event_record.c.data_source_id == p["ds"]))
    for s in conn.execute(q).mappings():
        if s["sleep_total_duration_minutes"] is not None:
            out.add("sleep:sleep_total_duration_minutes")
        if s["sleep_efficiency_score"] is not None:
            out.add("sleep:sleep_efficiency_score")
        if any(s[c] is not None for c in STAGE_COLS):
            out.add("sleep_stages")
    return out


def offending(conn, p) -> set:
    caps = for_device(conn, p["provider"], p["device_model"])
    allowed = {c["ow_target"] for c in caps.values() if c["available"]}
    return present_targets(conn, p) - allowed


def test_fake_data_contains_only_available_metrics():
    with db.engine.connect() as conn:
        bad = {p["label"]: sorted(offending(conn, p)) for p in patients(conn)}
    bad = {k: v for k, v in bad.items() if v}
    assert not bad, f"fake data contains metrics the capabilities table marks unavailable: {bad}"


def test_check_catches_a_forbidden_metric():
    """Guard the guard: SpO2 for a Polar Pacer Pro (no Elixir sensor) must be detected."""
    with db.engine.connect() as conn:
        trans = conn.begin()
        p = next(p for p in patients(conn) if p["device_model"] == "Polar Pacer Pro")
        assert offending(conn, p) == set()
        tid = conn.execute(select(db.series_type_definition.c.id).where(db.series_type_definition.c.code == "oxygen_saturation")).scalar()
        conn.execute(db.series_sample.insert().values(data_source_id=p["ds"], series_type_definition_id=tid,
                                                      recorded_at=text("now()"), window_seconds=60, value=97))
        assert offending(conn, p) == {"series:oxygen_saturation@spot"}
        trans.rollback()


def test_every_generated_capability_has_data():
    with db.engine.connect() as conn:
        seen = {}
        for p in patients(conn):
            seen.setdefault((p["provider"], p["device_model"]), set()).update(present_targets(conn, p))
        missing = {}
        for (prov, model), have in seen.items():
            for metric, c in for_device(conn, prov, model).items():
                if c["available"] and c["in_demo"] and c["ow_target"] not in have:
                    missing.setdefault(f"{prov}/{model}", []).append(metric)
    assert not missing, f"capabilities marked in_demo but no fake data generated: {missing}"


def test_capability_rows_are_complete():
    with db.engine.connect() as conn:
        rows = conn.execute(select(db.provider_capability)).mappings().all()
    assert rows
    for r in rows:
        where = f"{r['provider']}/{r['device_model']}/{r['metric']}"
        assert r["verification"] in VERIFICATIONS, where
        assert r["verified_on"], where
        if r["available"]:
            assert r["ow_target"] and r["algorithm_label"] and r["source_url"] and r["algorithm_owner"], where
        else:
            assert r["na_reason"], where


def test_feed_is_incremental():
    assert catch_up() == 0  # already caught up: nothing re-generated or duplicated


def test_ui_availability_comes_from_the_table():
    with db.engine.connect() as conn:
        pid = str(conn.execute(select(db.patient.c.id).where(db.patient.c.label == "CR-01")).scalar())
    c = TestClient(app, base_url="https://testserver")
    c.__enter__()
    assert c.post("/api/auth/login", json={"username": "dr.levi", "password": config.DEMO_PASSWORD},
                  headers={"X-Requested-With": "wcs"}).status_code == 200
    assert c.get(f"/api/patients/{pid}").json()["metrics"]["spo2"]["available"] is True
    try:
        with db.engine.begin() as conn:
            conn.execute(update(db.provider_capability).where(
                db.provider_capability.c.provider == "whoop", db.provider_capability.c.device_model == "Whoop 4.0",
                db.provider_capability.c.metric == "spo2").values(available=False, na_reason="TEST: switched off"))
        m = c.get(f"/api/patients/{pid}").json()["metrics"]["spo2"]
        assert m["available"] is False and m["na_reason"] == "TEST: switched off"
    finally:
        with db.engine.begin() as conn:
            sync(conn)
