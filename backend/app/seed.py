"""Reference data (always: series types, provider capabilities, first admin) and SYNTHETIC demo
patients (dev only). Demo data values come from app.feed, day by day from each connection date.

    python -m app.seed            # add demo data if there are no patients yet (needs a migrated DB)
    python -m app.seed --reset    # DROP all tables, re-run migrations, add demo data (destroys all data)

Production never runs this module: only `bootstrap_reference()` (called by app.migrate) is used there.

Each fake patient wears exactly one device for the whole window and belongs to one group.
Only metrics that device's API really exposes are generated (see catalog.py). The data has
realistic gaps (missed nights, multi-day gaps, low-wear days, one stale sync, one late enrolment).
Dates are anchored to the day the seed runs (last complete day = yesterday, UTC); the random
numbers are fixed per patient label, so values are reproducible.
"""
import logging
import random
import secrets
import sys
import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, insert, select, text

from . import config, db
from .auth import hash_password
from .capabilities import sync as sync_capabilities
from .capability_data import DEVICE_MODELS
from .catalog import PROVIDERS, SERIES_TYPES
from .derive import as_of_date

log = logging.getLogger("wcs.seed")
NS = uuid.UUID("6f1d3c55-8a54-4c4e-9a59-0d0e6b0a9b11")

GROUPS = [
    ("Cardiac rehabilitation", "12-week supervised exercise program after a cardiac event", "CR"),
    ("Long COVID clinic", "Post-acute COVID-19 follow-up; pacing and symptom monitoring", "LC"),
    ("Insomnia program (CBT-I)", "Cognitive behavioural therapy for insomnia, 8 sessions", "SL"),
]
CLINICIANS = [
    ("dr.levi", "Dr. Noa Levi", ["CR", "LC"]),
    ("dr.katz", "Dr. Yossi Katz", ["SL"]),
    ("dr.benari", "Dr. Maya Ben-Ari", ["LC"]),
]
PATIENTS_PER_GROUP = {"CR": 8, "LC": 7, "SL": 7}
DEVICE_TYPE = {"whoop": "band", "polar": "watch", "garmin": "watch"}


# ----------------------------------------------------------------------------- reference data
def bootstrap_reference() -> None:
    """Idempotent: series type definitions and the first admin account. No fake data."""
    with db.engine.begin() as conn:
        n_caps = sync_capabilities(conn)
        log.info("Provider capabilities synced (%d rows).", n_caps)
        existing = {r[0] for r in conn.execute(select(db.series_type_definition.c.code))}
        rows = [{"id": i, "code": c, "unit": u} for i, c, u in SERIES_TYPES if c not in existing]
        if rows:
            conn.execute(insert(db.series_type_definition), rows)

        has_admin = conn.execute(select(func.count()).select_from(db.account).where(db.account.c.role == "admin")).scalar()
        if not has_admin:
            pw = config.ADMIN_PASSWORD
            if not pw:
                pw = secrets.token_urlsafe(12)
                log.warning("Created admin %r with generated password: %s  (shown once; change it)", config.ADMIN_USERNAME, pw)
            conn.execute(insert(db.account).values(username=config.ADMIN_USERNAME.lower(), display_name="Administrator",
                                                   role="admin", password_hash=hash_password(pw)))


# ----------------------------------------------------------------------------- demo data
def seed_demo() -> None:
    """Fake groups, clinicians, patients and device connections. Data then comes from app.feed."""
    as_of = as_of_date()
    with db.engine.begin() as conn:
        gid = {}
        for name, desc, code in GROUPS:
            gid[code] = conn.execute(insert(db.program_group).values(name=name, description=desc).returning(db.program_group.c.id)).scalar()

        pw_hash = hash_password(config.DEMO_PASSWORD)
        for username, display, codes in CLINICIANS:
            aid = conn.execute(insert(db.account).values(username=username, display_name=display, role="clinician",
                                                         password_hash=pw_hash).returning(db.account.c.id)).scalar()
            conn.execute(insert(db.account_group), [{"account_id": aid, "group_id": gid[c]} for c in codes])

        providers = ["whoop", "polar", "garmin"]
        polar_n = 0
        for _, _, code in GROUPS:
            for k in range(PATIENTS_PER_GROUP[code]):
                label = f"{code}-{k + 1:02d}"
                provider = providers[(k + len(code) + ord(code[0])) % 3]
                if provider == "polar":
                    model = DEVICE_MODELS["polar"][polar_n % 2]  # Vantage V3 (Elixir sensors) / Pacer Pro (none)
                    polar_n += 1
                else:
                    model = DEVICE_MODELS[provider][0]
                rng = random.Random(f"wcs-demo-{label}")
                # most connected 90 days ago; the last patient of each group connected recently
                days = rng.randint(18, 24) if k == PATIENTS_PER_GROUP[code] - 1 else 90
                connected = as_of - timedelta(days=days - 1)
                _create_patient(conn, label, gid[code], provider, model, connected, rng)
        backfill_medical(conn)
    from .feed import catch_up
    n = catch_up(as_of)
    log.warning("Seeded SYNTHETIC demo patients; feed generated %d patient-days (through %s).", n, as_of)


def _create_patient(conn, label, group_id, provider, model, connected, rng):
    pid = uuid.uuid5(NS, label)
    age = random.Random(f"wcs-profile-{label}").randint(34, 76)  # same as app.feed.profile
    conn.execute(insert(db.ow_user).values(id=pid, external_user_id=f"demo-{label.lower()}", is_seed=True))
    rng.randint(1, 12), rng.randint(1, 28)  # keep the random sequence the feed and older seeds expect
    conn.execute(insert(db.personal_record).values(user_id=pid, birth_date=None,  # birth year only, kept on app.patient
                                                   sex=rng.random() < 0.5))
    conn.execute(insert(db.patient).values(id=pid, label=label, group_id=group_id, enrolled_on=connected,
                                           device_provider=provider, connection_status="connected",
                                           created_at=datetime.combine(connected, time(9, 0), timezone.utc)))
    conn_id = uuid.uuid5(pid, "connection")
    conn.execute(insert(db.user_connection).values(
        id=conn_id, user_id=pid, provider=provider, status="active", last_synced_at=None,
        created_at=datetime.combine(connected, time(9, 0), timezone.utc)))
    conn.execute(insert(db.data_source).values(
        id=uuid.uuid5(pid, "data_source"), user_id=pid, provider=provider, user_connection_id=conn_id, device_model=model,
        software_version={"Whoop 4.0": "fw 41.17", "Polar Vantage V3": "fw 6.2.4", "Polar Pacer Pro": "fw 5.1.2",
                          "Garmin Venu 3": "fw 15.22"}[model],
        source="synthetic-feed", device_type="band" if provider == "whoop" else "watch",
        device_id=f"{provider[:2].upper()}-{rng.randint(1000, 9999)}", original_source_name=PROVIDERS[provider]["vendor"]))


def reset() -> None:
    """Demo only: remove every table so migrations start from an empty database."""
    with db.engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS app CASCADE"))
        conn.execute(text("DROP SCHEMA IF EXISTS ow CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS public.alembic_version"))


SURGERY = {
    "CR": ["CABG (coronary bypass)", "Aortic valve replacement", "PCI with stent", "Mitral valve repair"],
    "LC": ["Lung biopsy"],
    "SL": ["Septoplasty"],
}
NOTES = [
    "Beta-blocker since surgery: resting HR expected lower.", "Reports poor sleep in the first weeks.",
    "Pacing plan agreed; avoid long sessions.", "Atrial fibrillation history; check irregular HR flags.",
    "Night shifts two days a week.", "Started CPAP last month.", None, None,
]


def demo_medical(label: str, code: str, joined: date, today: date, sex_bool) -> dict:
    """Deterministic, varied medical fields for a fake patient."""
    r = random.Random(f"wcs-medical-{label}")
    age = random.Random(f"wcs-profile-{label}").randint(34, 76)
    sex = "unknown" if r.random() < 0.06 else ("other" if r.random() < 0.04 else ("male" if sex_bool else "female"))
    height = round(r.uniform(165, 192) if sex == "male" else r.uniform(150, 178), 1)
    bmi = r.uniform(20.5, 34)
    surgery_type = surgery_date = None
    k = int(label.split("-")[1])
    if code == "CR" or (code == "LC" and k == 2) or (code == "SL" and k == 4):
        surgery_type = r.choice(SURGERY[code])
        surgery_date = today + timedelta(days=r.randint(-75, 30))     # some past, some upcoming
    weights, w = [], bmi * (height / 100) ** 2
    for dd in (0, 30, 60):
        if joined + timedelta(days=dd) <= today:
            weights.append((round(w, 1), joined + timedelta(days=dd)))
            w += r.uniform(-1.8, 1.0)
    return {"birth_year": joined.year - age, "sex": sex, "height_cm": height, "surgery_type": surgery_type,
            "surgery_date": surgery_date, "clinical_notes": r.choice(NOTES), "weights": weights}


def backfill_medical(conn) -> int:
    """Give fake patients without a weight history their medical fields (idempotent; dev demo only)."""
    today = as_of_date() + timedelta(days=1)
    rows = conn.execute(
        select(db.patient, db.personal_record.c.sex.label("pr_sex"), db.program_group.c.name.label("group_name"))
        .join(db.ow_user, db.ow_user.c.id == db.patient.c.id)
        .outerjoin(db.personal_record, db.personal_record.c.user_id == db.patient.c.id)
        .join(db.program_group, db.program_group.c.id == db.patient.c.group_id)
        .where(db.ow_user.c.is_seed.is_(True),
               ~select(db.patient_weight.c.id).where(db.patient_weight.c.patient_id == db.patient.c.id).exists())).mappings().all()
    for p in rows:
        code = p["label"].split("-")[0]
        m = demo_medical(p["label"], code, p["enrolled_on"], today, p["pr_sex"])
        weights = m.pop("weights")
        conn.execute(db.patient.update().where(db.patient.c.id == p["id"]).values(**m))
        for w, d in weights:
            conn.execute(insert(db.patient_weight).values(patient_id=p["id"], weight_kg=w, measured_on=d))
    return len(rows)


def main(argv) -> None:
    from .migrate import assert_at_head, run as migrate
    if "--reset" in argv:
        reset()
        migrate()
    assert_at_head()
    bootstrap_reference()
    with db.engine.connect() as conn:
        n = conn.execute(select(func.count()).select_from(db.patient)).scalar()
    if n:
        with db.engine.begin() as conn:
            filled = backfill_medical(conn)
            from .sleep import backfill_demo
            nights = backfill_demo(conn)
        if nights:
            log.warning("Added synthetic sleep-stage timelines to %d demo nights.", nights)
        if filled:
            log.warning("Added medical fields to %d existing demo patients.", filled)
        log.warning("Demo data not added: database already has %d patients.", n)
        return
    seed_demo()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    main(sys.argv[1:])
