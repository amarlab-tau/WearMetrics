"""Database engine and table definitions (SQLAlchemy Core).

Two schemas:
  ow   - mirrors the subset of Open Wearables' normalized model this app reads
         (user, user_connection, data_source, series_type_definition, series_sample,
          event_record + sleep_details, health_score). Real ingestion replaces the fake
          seed by filling these tables from Open Wearables (see README).
  app  - this application's own data: groups, patients, wear coverage, accounts,
         sessions, per-clinician settings and the audit log.
"""
from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, MetaData, Numeric,
    PrimaryKeyConstraint, String, Table, Text, UniqueConstraint, create_engine, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from . import config

engine = create_engine(config.DATABASE_URL, pool_pre_ping=True, future=True)
metadata = MetaData()

# ---------------------------------------------------------------- ow.* (Open Wearables shape)
ow_user = Table(
    "user", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("external_user_id", String(255), unique=True),
    Column("is_seed", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    schema="ow",
)

personal_record = Table(
    "personal_record", metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("ow.user.id", ondelete="CASCADE"), primary_key=True),
    Column("birth_date", Date),
    Column("sex", Boolean),  # OW convention: True=male, False=female, None=unknown
    schema="ow",
)

user_connection = Table(
    "user_connection", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("ow.user.id", ondelete="CASCADE"), nullable=False),
    Column("provider", String(64), nullable=False),
    Column("status", String(32), nullable=False),
    Column("last_synced_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    schema="ow",
)

data_source = Table(
    "data_source", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("ow.user.id", ondelete="CASCADE"), nullable=False),
    Column("provider", String(64), nullable=False),
    Column("user_connection_id", UUID(as_uuid=True), ForeignKey("ow.user_connection.id")),
    Column("device_model", String(100)),
    Column("software_version", String(100)),
    Column("source", String(100)),
    Column("device_type", String(32)),
    Column("device_id", String(100)),
    Column("original_source_name", String(100)),
    schema="ow",
)

series_type_definition = Table(
    "series_type_definition", metadata,
    Column("id", Integer, primary_key=True),
    Column("code", String(64), unique=True, nullable=False),
    Column("unit", String(10), nullable=False),
    schema="ow",
)

series_sample = Table(
    "series_sample", metadata,
    Column("external_id", String(255)),
    Column("data_source_id", UUID(as_uuid=True), ForeignKey("ow.data_source.id", ondelete="CASCADE"), nullable=False),
    Column("series_type_definition_id", Integer, ForeignKey("ow.series_type_definition.id"), nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
    Column("zone_offset", String(6)),
    Column("window_seconds", Integer),
    Column("value", Numeric, nullable=False),
    UniqueConstraint("data_source_id", "series_type_definition_id", "recorded_at", name="uq_series_sample_source_type_time"),
    schema="ow",
)

event_record = Table(
    "event_record", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("external_id", String(255)),
    Column("data_source_id", UUID(as_uuid=True), ForeignKey("ow.data_source.id", ondelete="CASCADE"), nullable=False),
    Column("category", String(32), nullable=False),
    Column("type", String(32)),
    Column("source_name", String(100)),
    Column("duration_seconds", Integer),
    Column("start_datetime", DateTime(timezone=True), nullable=False),
    Column("end_datetime", DateTime(timezone=True), nullable=False),
    Column("zone_offset", String(6)),
    schema="ow",
)

sleep_details = Table(
    "sleep_details", metadata,
    Column("record_id", UUID(as_uuid=True), ForeignKey("ow.event_record.id", ondelete="CASCADE"), primary_key=True),
    Column("sleep_total_duration_minutes", Integer),
    Column("sleep_time_in_bed_minutes", Integer),
    Column("sleep_efficiency_score", Numeric(5, 2)),
    Column("sleep_deep_minutes", Integer),
    Column("sleep_rem_minutes", Integer),
    Column("sleep_light_minutes", Integer),
    Column("sleep_awake_minutes", Integer),
    Column("is_nap", Boolean, server_default=text("false")),
    Column("provider_state", String(64)),
    schema="ow",
)

# The night's stage timeline (hypnogram): one row per continuous stage interval.
sleep_stage_interval = Table(
    "sleep_stage_interval", metadata,
    Column("record_id", UUID(as_uuid=True), ForeignKey("ow.event_record.id", ondelete="CASCADE"), nullable=False),
    Column("start_time", DateTime(timezone=True), nullable=False),
    Column("end_time", DateTime(timezone=True), nullable=False),
    Column("stage", String(16), nullable=False),   # awake | light | deep | rem | sleeping | in_bed | unknown (as in Open Wearables)
    PrimaryKeyConstraint("record_id", "start_time"),
    schema="ow",
)

workout_details = Table(
    "workout_details", metadata,
    Column("record_id", UUID(as_uuid=True), ForeignKey("ow.event_record.id", ondelete="CASCADE"), primary_key=True),
    Column("heart_rate_avg", Numeric(5, 1)),
    Column("heart_rate_max", Numeric(5, 1)),
    Column("energy_burned", Numeric(8, 1)),   # kcal
    Column("distance", Numeric(10, 1)),       # metres
    Column("steps_count", Integer),
    schema="ow",
)

health_score = Table(
    "health_score", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("ow.user.id", ondelete="CASCADE"), nullable=False),
    Column("data_source_id", UUID(as_uuid=True), ForeignKey("ow.data_source.id", ondelete="CASCADE")),
    Column("provider", String(64), nullable=False),
    Column("category", String(32), nullable=False),
    Column("value", Numeric(6, 3)),
    Column("qualifier", String(32)),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
    Column("zone_offset", String(6)),
    Column("components", JSONB),
    schema="ow",
)

# ---------------------------------------------------------------- app.* (this application)
program_group = Table(
    "program_group", metadata,
    Column("id", Integer, primary_key=True),
    # Unique among the groups a clinician belongs to (checked in app/routes/groups.py), not globally:
    # two clinicians may each run a "Cardiac rehab" group.
    Column("name", String(120), nullable=False),
    Column("description", Text),  # e.g. the treatment or programme
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    Column("created_by_clinician_id", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),  # NULL: seeded or admin-made
    schema="app",
)

PATIENT_PROVIDERS = ("whoop", "polar", "garmin", "oura", "file_import")
CONNECTION_STATUSES = ("not_connected", "pending", "connected", "error")

patient = Table(
    "patient", metadata,
    Column("id", UUID(as_uuid=True), ForeignKey("ow.user.id", ondelete="CASCADE"), primary_key=True),
    # The patient is this app's local copy of an Open Wearables user: id is shared with ow.user, and
    # synced data lives in the ow.* tables under that id. open_wearables_user_id is the id the real
    # Open Wearables server assigns once the patient is registered there (NULL until then).
    # Pseudonymous by design: no name, national ID, address or phone fields.
    Column("label", String(40), nullable=False),  # study code / display name, unique within its group
    Column("group_id", Integer, ForeignKey("app.program_group.id"), nullable=False, index=True),
    Column("enrolled_on", Date, nullable=False),
    Column("device_provider", String(32), nullable=False),
    Column("connection_status", String(16), nullable=False, server_default=text("'not_connected'")),
    Column("open_wearables_user_id", String(64), unique=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("created_by_clinician_id", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),  # NULL: seeded
    # Last time connection_status was checked with Open Wearables, and what it said when not connected.
    Column("connection_checked_at", DateTime(timezone=True)),
    Column("connection_message", Text),
    # Medical summary (all optional). Pseudonymous: birth YEAR only, never a full date of birth.
    # enrolled_on (above) is the program join date.
    Column("birth_year", Integer),
    Column("sex", String(8)),                 # female | male | other | unknown
    Column("height_cm", Numeric(5, 1)),
    Column("surgery_type", String(120)),
    Column("surgery_date", Date),             # planned or done
    Column("clinical_notes", Text),
    UniqueConstraint("group_id", "label", name="uq_patient_group_label"),
    CheckConstraint("sex IN ('female', 'male', 'other', 'unknown')", name="ck_patient_sex"),
    CheckConstraint("device_provider IN ('whoop', 'polar', 'garmin', 'oura', 'file_import')", name="ck_patient_device_provider"),
    CheckConstraint("connection_status IN ('not_connected', 'pending', 'connected', 'error')", name="ck_patient_connection_status"),
    schema="app",
)

# Wear coverage per day. Not an Open Wearables table: with real data it would be derived from
# heart-rate sample coverage within the sleep window. A day with no row = no record (never imputed).
daily_wear = Table(
    "daily_wear", metadata,
    Column("patient_id", UUID(as_uuid=True), ForeignKey("app.patient.id", ondelete="CASCADE"), nullable=False),
    Column("date", Date, nullable=False),
    Column("data_source_id", UUID(as_uuid=True), ForeignKey("ow.data_source.id")),
    Column("wear_minutes", Integer, nullable=False),
    Column("window_minutes", Integer, nullable=False),
    PrimaryKeyConstraint("patient_id", "date"),
    schema="app",
)

# What each provider (and, where it matters, each device model) really returns. One row per
# (provider, device_model, metric); device_model '*' applies to every model of that provider and is
# overridden by a model-specific row. Maintained in app/capability_data.py, synced at start-up.
provider_capability = Table(
    "provider_capability", metadata,
    Column("id", Integer, primary_key=True),
    Column("provider", String(32), nullable=False),
    Column("device_model", String(64), nullable=False, server_default=text("'*'")),
    Column("metric", String(48), nullable=False),
    Column("available", Boolean, nullable=False),
    Column("unit", String(32)),            # as the vendor reports it
    Column("stored_unit", String(32)),     # as stored in the Open Wearables-shaped tables
    Column("granularity", String(32)),     # per_night, per_day, per_cycle, per_sleep, spot_test, 5_min_samples, ...
    Column("vendor_endpoint", Text),
    Column("vendor_field", Text),
    Column("ow_target", Text),             # where the value lives, e.g. series:steps, health_score:recovery
    Column("algorithm_owner", String(32)), # whoop | polar | garmin | open_wearables | this_app
    Column("algorithm_label", Text),       # what the UI shows, e.g. "Whoop recovery score"
    Column("na_reason", Text),             # shown when available = false
    Column("note", Text),
    Column("source_url", Text),
    Column("verification", String(32), nullable=False),  # official_docs | open_wearables | unconfirmed
    Column("verified_on", Date),
    Column("in_demo", Boolean, nullable=False, server_default=text("true")),  # fake data generated for it
    UniqueConstraint("provider", "device_model", "metric", name="uq_provider_capability"),
    schema="app",
)

account = Table(
    "account", metadata,
    Column("id", Integer, primary_key=True),
    Column("username", String(80), unique=True, nullable=False),  # stored lower-case
    Column("display_name", String(120), nullable=False),
    Column("role", String(16), nullable=False),  # 'admin' | 'clinician'
    Column("password_hash", Text),  # NULL for accounts that only use an external IdP
    # SSO-ready: an OIDC/SAML login later maps (auth_provider, external_subject) -> account.
    Column("auth_provider", String(32), nullable=False, server_default=text("'local'")),
    Column("external_subject", String(255)),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    Column("last_login_at", DateTime(timezone=True)),
    UniqueConstraint("auth_provider", "external_subject", name="uq_account_external_identity"),
    schema="app",
)

account_group = Table(
    "account_group", metadata,
    Column("account_id", Integer, ForeignKey("app.account.id", ondelete="CASCADE"), nullable=False),
    Column("group_id", Integer, ForeignKey("app.program_group.id", ondelete="CASCADE"), nullable=False),
    PrimaryKeyConstraint("account_id", "group_id"),
    schema="app",
)

session = Table(
    "session", metadata,
    Column("token_hash", String(64), primary_key=True),  # sha256 of the cookie value; raw token never stored
    Column("account_id", Integer, ForeignKey("app.account.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("last_seen_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("ip", String(64)),
    Column("user_agent", String(255)),
    schema="app",
)

clinician_settings = Table(
    "clinician_settings", metadata,
    Column("account_id", Integer, ForeignKey("app.account.id", ondelete="CASCADE"), primary_key=True),
    Column("settings", JSONB, nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now()),
    schema="app",
)

clinician_group_settings = Table(
    "clinician_group_settings", metadata,
    Column("account_id", Integer, ForeignKey("app.account.id", ondelete="CASCADE"), nullable=False),
    Column("group_id", Integer, ForeignKey("app.program_group.id", ondelete="CASCADE"), nullable=False),
    Column("settings", JSONB, nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now()),
    PrimaryKeyConstraint("account_id", "group_id"),
    schema="app",
)

audit_log = Table(
    "audit_log", metadata,
    Column("id", BigInteger, primary_key=True),
    Column("at", DateTime(timezone=True), nullable=False, server_default=func.now(), index=True),
    Column("account_id", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    Column("username", String(80)),  # denormalised so the log survives account changes
    Column("action", String(48), nullable=False, index=True),
    Column("patient_id", UUID(as_uuid=True), index=True),
    Column("group_id", Integer),
    Column("detail", JSONB),
    Column("ip", String(64)),
    schema="app",
)

# Schema changes: edit the tables above, then create a migration (see README "Database migrations").


# One pull of a patient's data from Open Wearables into the ow.* tables. Queued by "Sync now", by a
# new connection, or by the scheduler; run by the worker (python -m app.ow_sync --loop).
ow_sync_job = Table(
    "ow_sync_job", metadata,
    Column("id", Integer, primary_key=True),
    Column("patient_id", UUID(as_uuid=True), ForeignKey("app.patient.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("trigger", String(16), nullable=False),           # manual | connected | scheduled
    Column("status", String(16), nullable=False, server_default=text("'queued'")),  # queued | running | done | error
    Column("requested_by", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    Column("window_start", DateTime(timezone=True)),
    Column("window_end", DateTime(timezone=True)),
    Column("stage", String(64)),          # human-readable progress
    Column("counts", JSONB),              # rows written per kind
    Column("error", Text),                # safe to show; never contains secrets
    CheckConstraint("status IN ('queued', 'running', 'done', 'error')", name="ck_ow_sync_job_status"),
    schema="app",
)


# A link a clinician gives a patient so the patient signs in to their own vendor account. The link
# carries a random token of ours (only its SHA-256 is stored); Open Wearables' connect token stays
# on the server and is used only when the patient presses "Connect". A new invite revokes the old.
connection_invite = Table(
    "connection_invite", metadata,
    Column("id", Integer, primary_key=True),
    Column("patient_id", UUID(as_uuid=True), ForeignKey("app.patient.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("provider", String(32), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("ow_connect_token", Text, nullable=False),        # scoped to one OW user; can only start a sign-in
    Column("created_by", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),  # Open Wearables' expires_at (7 days by default)
    Column("opened_at", DateTime(timezone=True)),            # patient pressed "Connect"
    Column("revoked_at", DateTime(timezone=True)),           # replaced by a newer link
    Column("connected_at", DateTime(timezone=True)),         # Open Wearables confirmed the connection
    schema="app",
)


# Weight over time; the latest measurement is the current weight.
patient_weight = Table(
    "patient_weight", metadata,
    Column("id", Integer, primary_key=True),
    Column("patient_id", UUID(as_uuid=True), ForeignKey("app.patient.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("weight_kg", Numeric(5, 1), nullable=False),
    Column("measured_on", Date, nullable=False),
    Column("recorded_by", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    schema="app",
)

# Who changed which medical field, when, from what to what.
patient_change = Table(
    "patient_change", metadata,
    Column("id", Integer, primary_key=True),
    Column("patient_id", UUID(as_uuid=True), ForeignKey("app.patient.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("account_id", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    Column("changed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("field", String(40), nullable=False),
    Column("old_value", Text),
    Column("new_value", Text),
    schema="app",
)

# A clinician's named overview filter (the URL query string of the filter panel).
saved_filter = Table(
    "saved_filter", metadata,
    Column("id", Integer, primary_key=True),
    Column("account_id", Integer, ForeignKey("app.account.id", ondelete="CASCADE"), nullable=False),
    Column("name", String(80), nullable=False),
    Column("query", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("account_id", "name", name="uq_saved_filter_name"),
    schema="app",
)

# A patient's care team: a contact list (no login, no access rights). Removing someone keeps the row
# (removed_at) so earlier feedback still shows who it came from.
care_team_member = Table(
    "care_team_member", metadata,
    Column("id", Integer, primary_key=True),
    Column("patient_id", UUID(as_uuid=True), ForeignKey("app.patient.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("profession", String(32), nullable=False),          # key from app.feedback.PROFESSIONS
    Column("profession_other", String(80)),                    # only when profession == 'other'
    Column("name", String(120), nullable=False),
    Column("contact", String(200)),                            # the clinician's own phone / email, optional
    Column("added_by", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    Column("added_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("removed_at", DateTime(timezone=True)),
    Column("removed_by", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    schema="app",
)

# Free-text clinician feedback, one row per note. Written by the signed-in account, optionally on behalf of
# a care-team member. Edits keep the previous text in clinician_feedback_revision; delete is soft.
clinician_feedback = Table(
    "clinician_feedback", metadata,
    Column("id", Integer, primary_key=True),
    Column("patient_id", UUID(as_uuid=True), ForeignKey("app.patient.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("author_id", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    Column("member_id", Integer, ForeignKey("app.care_team_member.id", ondelete="SET NULL")),
    Column("body", Text, nullable=False),
    Column("about_from", Date),                                # no longer used (kept: migrations are additive)
    Column("about_to", Date),
    Column("noted_at", DateTime(timezone=True), nullable=False, server_default=func.now()),  # when given; defaults to now, editable
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True)),
    Column("deleted_at", DateTime(timezone=True)),
    Column("deleted_by", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    schema="app",
)

clinician_feedback_revision = Table(
    "clinician_feedback_revision", metadata,
    Column("id", Integer, primary_key=True),
    Column("feedback_id", Integer, ForeignKey("app.clinician_feedback.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("body", Text, nullable=False),                      # the text as it was before this edit
    Column("member_id", Integer),
    Column("about_from", Date),
    Column("about_to", Date),
    Column("noted_at", DateTime(timezone=True)),
    Column("replaced_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("replaced_by", Integer, ForeignKey("app.account.id", ondelete="SET NULL")),
    schema="app",
)
