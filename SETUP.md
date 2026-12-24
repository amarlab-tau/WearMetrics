# Setup

There are two Compose files. They are separate projects and share nothing.

| File | Use | Data | Volume | URL |
|---|---|---|---|---|
| `docker-compose.yml` | **Production** (real data) | empty except the admin account | external `wcs_pgdata`, never deleted by Compose | http://localhost:8080 (put HTTPS in front) |
| `docker-compose.dev.yml` | **Demo on a laptop** | fake patients and clinicians, fed day by day | normal `wcs-dev_pgdata`, disposable | http://localhost:8081 |

`docker compose …` with no `-f` always means production. The demo always needs `-f docker-compose.dev.yml`.

## Production

### One-time setup

```bash
cp .env.example .env          # set POSTGRES_PASSWORD (long, random) and ADMIN_PASSWORD
./scripts/init-volume.sh      # creates the Docker volume wcs_pgdata and ./backups (mode 700)
docker compose up -d --build
docker compose logs app | grep -i admin     # only if you left ADMIN_PASSWORD empty
```

- The database lives in the Docker volume `wcs_pgdata`. It is declared `external: true`, so Compose
  never creates or deletes it, and `docker compose down -v` leaves it alone.
- If the volume is missing, `docker compose up` stops with
  `external volume "wcs_pgdata" not found`. Run `./scripts/init-volume.sh`; it never touches a volume
  that already exists.
- `POSTGRES_PASSWORD` is stored in the volume on first start. Changing it in `.env` later does not
  change the database password.

### Backups

The `backup` service runs `pg_dump` every night (default 02:30, set `BACKUP_TIME` and `TZ` in `.env`)
into **`./backups`** on the host. That is a plain folder, outside Docker volumes, so nothing Docker
does can remove it.

- **Files:** `backups/wcs-YYYYMMDD-HHMMSS.dump` (Postgres custom format). Each dump is checked with
  `pg_restore --list` before it is kept.
- **Retention:** 30 days (`BACKUP_RETENTION_DAYS`). A backup is deleted only if it is older than
  that **and** not among the newest 30 files, so a run of failed nights never deletes your last good
  backups.
- **On start:** if there is no backup from the last 20 hours, one is taken immediately.
- **Log:** every run writes `OK …` or `FAILED …` (with the error) to `docker compose logs backup`
  and to `backups/backup.log`. The service reports *unhealthy* in `docker compose ps` if no backup
  has succeeded for 26 hours.
- **Back up right now:** `docker compose exec backup /bin/sh /scripts/backup.sh once`
- **Permissions:** the dumps contain patient data and are written owner-only (600). Copy `./backups`
  off the machine (encrypted) on a schedule; a backup on the same disk does not survive disk loss.

### Restore

```bash
./scripts/restore.sh                                  # choose from a list
./scripts/restore.sh backups/wcs-20261209-023000.dump # or name the file
```

The script:

1. checks the file is a readable dump;
2. asks you to type `restore wcs`;
3. saves the current database to `backups/pre-restore-….dump`;
4. stops the app and backup services;
5. restores in a **single transaction**, so on any error the database is left unchanged;
6. starts the services again.

The result is logged in `backups/backup.log`. To undo a restore, restore the `pre-restore-…` file.

### Upgrading

```bash
docker compose exec backup /bin/sh /scripts/backup.sh once   # fresh backup first
docker compose up -d --build
docker compose logs app | grep wcs.migrate                    # "Applying … migration(s)" / "up to date"
```

Schema migrations run automatically when the app container starts, before it serves requests. A
migration that would drop a table or column is **refused** (the app container exits with
`REFUSED: …` and nothing changes); see README "Database migrations" for how to apply one deliberately.

## Demo (laptop)

```bash
docker compose -f docker-compose.dev.yml up --build     # http://localhost:8081
docker compose -f docker-compose.dev.yml down -v        # wipe it completely: safe, demo data only
```

The demo runs `seed` once (fake patients and connections) and `feed`, which generates data day by
day from each connection date, checking every 15 minutes for a new day.

Logins: `dr.levi`, `dr.katz` and `dr.benari` with password `demo-clinician-2026`; `admin` with
`admin-password-123`. The demo has no backups and must never hold real data.
