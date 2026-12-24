# Wearable clinician summary (prototype)

An open-source, self-hostable web app that turns normalized consumer-wearable data (Whoop, Polar,
Garmin) into a clinician-legible summary: daily aggregates, multi-day trends, personal baselines,
explicit data quality, and the device and vendor algorithm behind every value.

> **Status: prototype with synthetic data only.** No real devices are connected. Research use
> only; not for diagnosis. Flags show where a clinician's own rules matched. They are not clinical
> interpretations.

## Quick start

**Demo on a laptop (fake data, disposable):**

```bash
docker compose -f docker-compose.dev.yml up --build      # http://localhost:8081
```

| Account | Password | Sees |
|---|---|---|
| `dr.levi` | `demo-clinician-2026` | Cardiac rehabilitation, Long COVID clinic |
| `dr.katz` | `demo-clinician-2026` | Insomnia program (CBT-I) |
| `dr.benari` | `demo-clinician-2026` | Long COVID clinic |
| `admin` | `admin-password-123` | Admin screens only (no patient data) |

There are 22 fake patients across 3 groups. Each has one device: Whoop 4.0, Polar Vantage V3,
Polar Pacer Pro or Garmin Venu 3. Data runs from each patient's connection date (up to 90 days
ago) and grows by one day every morning. It includes missed nights, multi-day gaps, low-wear days,
three patients whose devices sync 4 days late, and three recent connections.

**Production (real data):** see **[SETUP.md](SETUP.md)**. It covers the one-time volume setup
(`scripts/init-volume.sh`), the nightly backups to `./backups`, and restore
(`scripts/restore.sh`).

## Never run

| Command | Why |
|---|---|
| `docker compose down -v` | Only ever with the dev file: `docker compose -f docker-compose.dev.yml down -v`. The production database volume is external, so it would survive, but don't rely on that. |
| `docker volume rm wcs_pgdata` | Deletes the production database. Only a restore from `./backups` brings it back. |
| `docker system prune --volumes` | Deletes every Docker volume not attached to a running container, including `wcs_pgdata` whenever the stack is stopped. |

## What's in it

- **Login.** Passwords are hashed with argon2id. The session is a random token in an HttpOnly,
  SameSite=Strict, Secure cookie; only its SHA-256 is stored. You are signed out after 15 minutes
  of inactivity, enforced by the server, with a one-minute warning in the browser. Sessions also
  have a 12-hour absolute limit. Repeated failed logins are throttled.
- **Access control on the server.** A clinician sees only the patients in groups assigned to them.
  Asking for any other patient returns 404 and is audited. The admin role manages accounts, group
  assignments and groups, and reads the audit log. Being an admin does **not** grant access to
  patient data.
- **Audit log** (`app.audit_log`). Records patient views, overview views (with the list of
  patients shown), denied access, logins, failed and blocked logins, logouts, session expiry,
  settings changes and admin actions.
- **Creating groups and patients.** Clinicians can create a group ("New group" on the overview;
  they become its member) and add patients to their own groups ("Add patient" on the overview or on
  a group). A patient record is pseudonymous: a study code (unique within its group), the group,
  one device provider (Whoop, Polar, Garmin, Oura or file import) and an enrolment date. There are
  no fields for names, ID numbers or contact details, and the API refuses any extra fields. Group
  names are unique per clinician. Editing, deleting and inviting other clinicians are not built
  yet; an administrator can add clinicians to a group on the Admin page.
- **Not connected ≠ missing.** A new patient starts as **Not connected**. On the overview they are
  listed under "Awaiting device connection", apart from the data table. Their patient page says
  "No data yet: device not connected", with no days, baseline or flags. "Missing data" is used only
  for a day when a *connected* device sent nothing.
- **Group overview.** Patients grouped by program, with device, last sync (stale syncs
  highlighted), wear over the last 7 days, the clinician's chosen metrics (latest value, change
  against baseline, 30-day sparkline) and active flags. Filter by search, group, device and
  "flagged only"; sort by column.
- **Patient page.** Device and sync header, 7/30/90-day range, a data-quality strip, and a Daily
  summary table with flag status. Below that, stacked trend charts in Sleep, Activity and Body
  sections, each with a baseline band and highlighted deviations, plus a selected-day panel showing
  full provenance down to the vendor field name.
- **Two patient pages: Wearable data | Clinician feedback** (tabs under the patient name;
  `#/patients/{id}` and `#/patients/{id}/feedback`). The data page shows the medical summary, then
  the date bar, then only the flags that matched in the period ("No active flags" otherwise).
- **Care team** (`app.care_team_member`): a contact list per patient: profession (physician,
  nurse, dietitian, nutritionist, physical therapist, physiologist, psychologist, or Other with a
  free-text name), name and optional work contact. Contacts have no login and get no access.
  Removing someone keeps the row so their earlier feedback still shows who it came from.
- **Feedback page layout.** Left: the clinicians (care-team members, plus app users who wrote
  feedback themselves; you are always listed), sorted by latest feedback, and "Add clinician".
  Right: the selected clinician's most recent note only, with a date picker / ◀ ▶ to open an older
  one, an optional History list (date + first line, click to open), and "Add feedback".
- **Clinician feedback** (`app.clinician_feedback`): free-text notes, newest first, written by the
  signed-in clinician, optionally on behalf of a care-team member. Each note has one date and time, filled in
  automatically with the current time and editable (not in the future); notes sort by it.
  Everyone with access to the patient reads all notes. Only the author can edit or delete, for 24 h;
  every edit keeps the previous text (`app.clinician_feedback_revision`); delete is soft. The audit
  log records each add/edit/delete with the note id and length, never the text.
- **Per-clinician settings** (stored in Postgres): which metrics appear and in what order, on both
  screens; flag rules (change against baseline in % or units, fixed threshold, outside band, days
  with no data, low-wear days, each with a consecutive-day requirement); default time range; and
  flag look-back. Any field can be overridden per treatment group.

### Never hiding missing data

- A day with no record stays an empty column. Lines are not drawn across gaps, and nothing is
  interpolated.
- A metric the device does not provide shows **"Not available for this device"** with the reason,
  e.g. "Polar provides on-demand SpO₂ spot tests only, not a nightly value". It is never shown as
  "missing".
- A day with a record but no value for one metric shows as "No value reported".
- Low-wear days (less than 80% of the sleep window worn) are drawn hollow and left out of baselines
  and flags.

## Architecture

```
frontend/   React + Vite + Recharts (built into static files)
backend/    FastAPI + SQLAlchemy Core + psycopg 3 + argon2-cffi
  app/catalog.py   metric catalog: which device provides what, vendor algorithm and field
  app/derive.py    versioned derivations: daily assembly, data quality, baselines, flag rules
  app/prefs.py     settings schema, validation, defaults, resolution order
  app/auth.py      sessions, access checks, audit
  app/migrate.py   runs Alembic migrations at start-up (with the no-drop guard), then reference data
  app/capability_data.py   verified provider/device capabilities (synced into app.provider_capability)
  app/seed.py      reference data + first admin; synthetic demo patients (dev only)
  app/feed.py      synthetic day-by-day data feed (dev only)
  migrations/      Alembic environment and versions/ (0001_initial_schema.py, …)
Dockerfile  builds the frontend, then one Python image serves the API and the UI from one origin
docker-compose.yml       PRODUCTION: app + postgres:17 + nightly backup; external volume wcs_pgdata
docker-compose.dev.yml   DEMO: fake data, disposable volume, port 8081
scripts/                 init-volume.sh, restore.sh, backup.sh (run by the backup service)
```

Runtime dependencies are deliberately few: five Python packages, plus React and Recharts.

### Data model: shaped like Open Wearables

Schema `ow` mirrors the subset of the [Open Wearables](https://github.com/the-momentum/open-wearables)
normalized model this app reads:

| Table | Used for |
|---|---|
| `user`, `personal_record` | patient identity (pseudonymous), birth date, sex |
| `user_connection` | provider, status, `last_synced_at` |
| `data_source` | provenance: provider, device model, firmware, device id |
| `series_type_definition` + `series_sample` | daily values: `resting_heart_rate`, `heart_rate_variability_rmssd`, `oxygen_saturation`, `respiratory_rate`, `skin_temperature`, `skin_temperature_deviation`, `steps`, `active_energy`, `active_time`, `garmin_body_battery`, `garmin_stress_level` |
| `event_record` + `sleep_details` | nightly sleep: total sleep, in bed, efficiency, deep/REM/light/awake minutes |
| `health_score` | vendor scores: `recovery`, `sleep`, `strain` |

Schema `app` holds this app's own data: groups, patients, `daily_wear` (wear coverage),
accounts, sessions, settings and audit log.

**The patient record and Open Wearables.** A patient is this app's local copy of an Open
Wearables user: `app.patient.id` is also the `ow.user.id` that synced data is stored under.
Fields ready for connecting:

| Column | Meaning |
|---|---|
| `device_provider` | `whoop`, `polar`, `garmin`, `oura` or `file_import` (one device per patient) |
| `connection_status` | `not_connected` (default), `pending`, `connected`, `error` |
| `open_wearables_user_id` | the user id the Open Wearables server assigns; empty until registered there |
| `created_at`, `created_by_clinician_id` | who added the patient, and when |

The app does not call Open Wearables yet. Only `connected` patients are read from the `ow` tables.
Oura and file import have no capability rows yet, so there's no demo data for them; add verified
rows before showing their data.

Notes for real ingestion:

- `daily_wear` is not an Open Wearables table. With real data it would be derived from the
  coverage of heart-rate samples in the sleep window.
- Series-type integer IDs match Open Wearables where they were known (2, 7, 20, 46, 50, 80, 81, 223).
  The others (`respiratory_rate`, `active_time`, `garmin_stress_level`) use app-local IDs of 1000
  and above. Map them by `code`.
- Daily aggregates are read as one value per day. Open Wearables can return the same through
  `GET /api/v1/users/{id}/timeseries?resolution=1day`, `/events/sleep` and `/health-scores`.

**Replacing the fake data:** write an ingestion job that pulls from an Open Wearables instance into
the `ow` tables (or point the app at an OW database) and fill `daily_wear`. Fake data only ever
comes from `python -m app.seed`, which only the dev Compose file runs.
Nothing in `derive.py` or the UI depends on the seed.

### Open Wearables: connecting a patient's device

The clinician never signs in to a patient's vendor account.

1. Adding a patient creates a matching Open Wearables user (`POST /api/v1/users`, with only this app's
   internal id; no name or email). Its id is stored in `patient.open_wearables_user_id`.
2. **Invite patient to connect** asks Open Wearables for a connect token
   (`POST /api/v1/users/{id}/connect-token`, valid 7 days: OW's `connect_token_expire_days`) and shows
   the clinician a link to this app's public page `/connect/<token>`, with Copy link and a QR code.
   Status becomes `pending`. Only a SHA-256 of the link's token is stored. The OW token stays on the
   server, so a new link cancels the old one.
3. The patient opens the link on their own device. The page has no clinician interface and no patient
   details, just one button. It starts the vendor sign-in with the connect token, never the API key
   (`GET /api/v1/oauth/{provider}/authorize`, header `X-Open-Wearables-Connect-Token`). After accepting,
   the patient lands on Open Wearables' page "<Provider> is connected".
4. Status becomes `connected` only when Open Wearables lists an active connection
   (`GET /api/v1/users/{id}/connections`). The patient page asks every 5 s, and the `ow-sync` worker
   checks too. A link that expires unused sets the status to `error`, with a prompt to send a new link.

**Local limitation:** with everything on `localhost`, the link and the vendor's redirect only work on
the computer running both stacks. Real patients need this app and Open Wearables on public HTTPS
addresses (set `PUBLIC_BASE_URL` and `OPEN_WEARABLES_FRONTEND_URL`), with the vendor's redirect URL
updated to match.

### Medical summary, filters and periods

- **Medical summary** (patient page, editable; also in Add patient). Fields: birth year (age shown;
  no full date of birth), sex, height, a weight history (the latest weight is current; BMI from it),
  surgery type and date (planned or done), program join date (= `enrolled_on`, default the date the
  patient was added) and short clinical notes. Derived: days to surgery (0 on the day), days since
  surgery, and days in program (0 on the join day). Every change goes to `app.patient_change`
  (who, when, field, old and new value). Validation: height 100–230 cm, weight 25–350 kg, birth year
  within 120 years, surgery date within −20/+3 years, no future join or measurement dates.
- **Overview filters** (server-side, `GET /api/overview?...`): flags (any, or specific rules), days
  to and since surgery, days in program, age, weight, BMI, sex, device, connection status, and wear
  below X % over the last 7 or 30 days. Different filters combine with AND; several values in one
  filter combine with OR. The query is kept in the URL, and filter sets can be saved by name
  (`/api/filters`, per clinician). The overview table itself is unchanged.
- **Summary cards and per-day charts** (`GET /api/patients/{id}/summary?scope=&end=`, logic in
  `app/period_summary.py`): the same layout for Day, Week and Month. It has activity, heart, sleep and
  data-quality cards, each with its data source and, when empty, the reason. Totals add every day
  with a value. Daily averages use only good-wear days (≥80 % worn). "vs last week/month" compares
  daily averages with the previous period of the same length. Week and Month charts: mean HR with a
  min–max band and the app's resting HR; steps with the daily average; workout + other active time;
  sleep. No-data days are hatched; low-wear days are greyed out and not plotted. Below them come
  the metrics table, flags and the period's workouts.
- **Day / Week / Month** on the patient page: rolling 1, 7 or 30 days ending on the selected day,
  with arrows that move by one period. Flags and the latest values in the table use the period.
  Baselines stay rolling: the 28 good days before each day. In Week and Month, days with no data
  or low wear are gaps. Surgery and program-join dates can be marked on the charts.

### Real-data notes (Polar via Open Wearables)

- **Patient page:** a day view (date arrows, Today, measured totals, and a 24-hour timeline with
  heart rate, sleep, workouts, not-worn periods and the last sync). Below it: flags, a table of
  measured metrics only (latest value, baseline, data source) and trends. Vendor scores (sleep score,
  Nightly Recharge status, cardio load, recovery, stress) are not shown on the patient page.
- **Overnight resting HR, calculated by this app:** the lowest 30-minute average of continuous heart
  rate between 00:00 and 07:00 local time, with ≥3 h of data. It is shown next to the device's own
  value (Polar: Nightly Recharge overnight average) and labelled "calculated by this app".
- **Open Wearables time bug:** Open Wearables stores Polar's continuous heart rate and per-minute steps
  in local clock time labelled as UTC (seen in `polar/data_247.py`, `_hhmm_to_datetimes`). This app
  shifts them back by the patient's UTC offset, taken from records that carry one, and fetches up to
  now + offset so the newest hours are included. Set `OW_POLAR_LOCAL_TIME_FIX=false` once Open
  Wearables is fixed.
- **Polar Loop and AccessLink (checked 16 Dec 2026):** AccessLink returned no sleep and no Nightly
  Recharge (`/v3/users/sleep/available` and `/v3/users/nightly-recharge` were empty), although Polar Flow
  showed both. Continuous HR and daily activity work.

### What each device provides: the capabilities table

`app.provider_capability` holds one row per provider, device model and metric. Each row records:
whether it's available, the vendor's unit and the stored unit, granularity, vendor endpoint and
field, where the value is stored, who owns the algorithm, the label the UI shows, the reason when
it's not available, a source link, a verification level and the verified date.

- **Source of truth:** `backend/app/capability_data.py`, synced into the table at every start.
  The **Devices** page shows the table.
- **The UI reads availability from the table.** "Not available for this device" and its reason
  come from the row, not from code.
- **Device models matter.** Model `*` covers all of a provider's models, and a model row
  overrides it. Example: Polar Vantage V3 has Elixir sensors (skin temperature, SpO₂ and ECG spot
  tests); Polar Pacer Pro does not.
- **Verification levels:**
  - `official_docs`: Whoop API v2 and Polar AccessLink v3 docs, cross-checked with Open
    Wearables' provider code.
  - `open_wearables`: all Garmin rows. Garmin's field spec is behind the developer-portal login,
    so these are checked against Open Wearables' Garmin integration only.
  - `unconfirmed`: which model has which sensor.
- **Notable facts:**
  - Whoop has `cycle.step_count` (null if the strap wasn't worn all cycle), but no continuous
    HR, sleep timeline or ECG.
  - Whoop skin temperature is absolute °C; Garmin's is deviation only; Polar gives both.
  - Polar "resting HR" is the Nightly Recharge overnight average.
  - Garmin respiration is a *waking* average.
  - Sleep efficiency comes only from Whoop. Open Wearables derives it for Polar and Garmin;
    that derived value isn't shown here.
- **Available but not charted:** continuous HR, sleep timelines and workouts are in the table
  (`in_demo = false`) and listed on the patient's device card.

### Fake data (dev only)

- `python -m app.seed` creates the fake groups, clinicians, patients and device connections.
- `python -m app.feed` generates each patient's data **day by day from their connection date**,
  like a sync, with no history before that. In the dev stack, the `feed` service catches up at
  start, then checks every 15 minutes and adds any new day. Values are deterministic per patient and date.
- Only rows the capabilities table marks available (and `in_demo`) for that patient's provider
  **and** device model are generated. They use the provider's own granularity (per cycle, per
  night, per day, spot tests) and are stored the way Open Wearables normalizes them.
- `tests/test_capabilities.py`:
  - **fails if any stored value belongs to a metric the table marks unavailable** for that
    device;
  - checks that every generated capability actually has data;
  - checks that the UI's availability follows the table.

### Baselines and flags

- Baseline: median of up to 28 earlier good-wear days with a value. At least 14 days are needed;
  until then the page shows "baseline building". There is no look-ahead.
- Band: median ± max(2 × 1.4826 × MAD, a minimum width per metric), clipped to the metric's valid
  scale.
- A rule fires on a day when its condition holds for the required number of consecutive days. A
  day with no data breaks the run.
- A flag is *active* if its rule fired within the look-back window (default 7 days).
- The derivation version (`daily-derive/0.2.0`) is shown on screen.

## Development

```bash
# Postgres on localhost (any way you like), then:
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
export DATABASE_URL=postgresql+psycopg://USER:PASS@localhost:5432/wcs ADMIN_PASSWORD=admin-password-123
.venv/bin/python -m app.migrate               # apply migrations (+ first admin)
.venv/bin/python -m app.seed                  # fake demo data (once); --reset wipes and re-seeds
.venv/bin/uvicorn app.main:app --reload --port 8000
.venv/bin/pytest -q                           # API + migration tests (needs the seeded DB)
# or, with the dev stack running, in a container against a throwaway database:
#   docker compose -f docker-compose.dev.yml exec db psql -U wcs -c 'CREATE DATABASE wcs_test'
#   docker run --rm --network wcs-dev_default -v "$PWD/backend:/src" -w /src \
#     -e ADMIN_PASSWORD=admin-password-123 \
#     -e DATABASE_URL=postgresql+psycopg://wcs:dev-only-not-secret@db:5432/wcs_test python:3.12-slim \
#     sh -c 'pip install -q -r requirements-dev.txt && python -m app.seed --reset && pytest -q'

cd ../frontend && npm install && npm run dev  # http://localhost:5173 (proxies /api to :8000)
```

API docs: `/api/docs`.

## Database migrations

The schema is managed with [Alembic](https://alembic.sqlalchemy.org). The tables are defined in
`backend/app/db.py` and the migrations live in `backend/migrations/versions/`.

- **At start-up:** the app container runs `python -m app.migrate` and only then starts the web
  server. It applies any pending migrations under a Postgres advisory lock, so only one container
  migrates at a time. If the database is not at the latest revision, the web app refuses to start.
- **Never destructive automatically:** if a pending migration's `upgrade()` contains `drop_table`,
  `drop_column`, `DROP TABLE/COLUMN/SCHEMA` or `TRUNCATE`, start-up stops with `REFUSED: …`
  and changes nothing.
- **Fake data is separate:** `python -m app.seed` runs only as the `seed` service in
  `docker-compose.dev.yml`, never in production.

### When you change the schema

1. Edit the table definitions in `backend/app/db.py`.
2. Generate a migration against a local database that is at the current head:
   ```bash
   cd backend
   .venv/bin/python -m app.migrate                                        # local DB at head
   .venv/bin/alembic revision --autogenerate --rev-id 0002 -m "add patient notes"
   ```
   Use the next number as `--rev-id` (0002, 0003, …) so files sort in order.
3. **Read the generated file.** Autogenerate does not detect renames: a rename shows up as a drop
   plus an add, which would lose data. Write it as `op.alter_column(..., new_column_name=...)`
   instead. New columns on existing tables should be nullable or have a `server_default`.
   Data changes (backfills) go in the migration as `op.execute(...)`.
4. Check that models and migrations agree, then test:
   ```bash
   .venv/bin/alembic upgrade head && .venv/bin/alembic check   # "No new upgrade operations detected."
   .venv/bin/pytest -q tests/test_migrations.py
   ```
   `test_models_and_migrations_agree` fails if `db.py` and the migrations drift apart.
5. Commit the model change and the migration together. Deployments apply it on the next start.

### A migration that really must drop something

Take a backup (`docker compose exec backup /bin/sh /scripts/backup.sh once`), then apply that one
revision deliberately:

```bash
docker compose run --rm -e ALLOW_DESTRUCTIVE_MIGRATION=0007 app python -m app.migrate
docker compose up -d
```

`downgrade()` functions exist for development only and are never run automatically.

## Security notes and limits

- Put a TLS-terminating reverse proxy in front and keep `COOKIE_SECURE=true`. Set
  `FORWARDED_ALLOW_IPS` to the proxy's address so audit IPs are real. The proxy must pass the
  original `Host` header (it is checked against `Origin` on state-changing requests).
- The login throttle is in-process. Run one app worker, or move the throttle to the database
  before scaling out.
- Single sign-on is not built. To add it:
  - Accounts already carry `auth_provider` and `external_subject` (unique together), and the
    password hash may be NULL.
  - An OIDC/SAML callback would resolve the identity to an account and call `auth.start_session()`.
  - Authorisation, sessions and audit stay unchanged.
- Backups in `./backups` contain patient data. Keep the folder owner-only, and copy it off the
  machine encrypted.
- Not yet built: PDF export, cohort analytics, dark mode, ingestion jobs.

## Licence

MIT. See [LICENSE](LICENSE).
