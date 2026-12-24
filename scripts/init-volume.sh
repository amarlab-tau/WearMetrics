#!/usr/bin/env bash
# One-time production setup: create the external Postgres volume and the host backup folder.
# Safe to run again: an existing volume is never touched.
set -euo pipefail
VOLUME=wcs_pgdata
cd "$(dirname "$0")/.."

command -v docker >/dev/null || { echo "ERROR: docker not found. Install Docker first." >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "ERROR: Docker is not running." >&2; exit 1; }

if docker volume inspect "$VOLUME" >/dev/null 2>&1; then
  echo "Volume $VOLUME already exists. Nothing changed."
else
  docker volume create --label com.wcs.protected=true --label com.wcs.purpose=postgres-data "$VOLUME" >/dev/null
  echo "Created volume $VOLUME (external to Compose: 'docker compose down -v' will not delete it)."
fi

mkdir -p backups
chmod 700 backups
echo "Backup folder: $(pwd)/backups (owner-only permissions)."
echo
echo "Next: cp .env.example .env, set the secrets, then: docker compose up -d --build"
