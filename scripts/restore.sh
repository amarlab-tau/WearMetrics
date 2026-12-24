#!/usr/bin/env bash
# Restore the PRODUCTION database (docker-compose.yml) from a backup in ./backups.
#
#   scripts/restore.sh                    # pick from a list of backups
#   scripts/restore.sh backups/wcs-20261209-023000.dump
#
# Steps: verify the file -> confirm -> safety dump of the current database
# (backups/pre-restore-*.dump) -> stop app + backup -> restore in ONE transaction
# (on any error nothing changes) -> start app + backup again.
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f docker-compose.yml)

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "$(date '+%Y-%m-%dT%H:%M:%S%z') $*" | tee -a backups/backup.log; }

"${COMPOSE[@]}" ps --status running --services 2>/dev/null | grep -qx db \
  || die "the production db container is not running. Start it: docker compose up -d db"

file="${1:-}"
if [[ -z "$file" ]]; then
  files=()
  while IFS= read -r f; do files+=("$f"); done < <(ls -1t backups/wcs-*.dump backups/pre-restore-*.dump 2>/dev/null | head -40)
  (( ${#files[@]} )) || die "no backups found in ./backups"
  echo "Available backups (newest first):"
  for i in "${!files[@]}"; do
    printf "  %2d) %s  %6s  %s\n" "$((i + 1))" "$(basename "${files[$i]}")" "$(du -h "${files[$i]}" | cut -f1)" \
      "$(date -r "${files[$i]}" '+%Y-%m-%d %H:%M' 2>/dev/null || stat -c %y "${files[$i]}" | cut -c1-16)"
  done
  read -rp "Restore which backup? [1-${#files[@]}] " n
  [[ "$n" =~ ^[0-9]+$ ]] && (( n >= 1 && n <= ${#files[@]} )) || die "invalid choice"
  file="${files[$((n - 1))]}"
fi
[[ -s "$file" ]] || die "backup file not found or empty: $file"

echo "Checking $file ..."
entries=$("${COMPOSE[@]}" exec -T db pg_restore --list < "$file" | grep -vc '^;' || true)
(( entries > 0 )) || die "$file is not a readable pg_dump archive"

cat <<MSG

  About to REPLACE the production database "wcs" with:
      $file  ($(du -h "$file" | cut -f1), $entries archive entries)
  All changes made after that backup will be lost. The app is stopped during the restore.
  A safety copy of the current database is saved first.

MSG
read -rp 'Type "restore wcs" to continue: ' answer
[[ "$answer" == "restore wcs" ]] || die "not confirmed; nothing changed"

umask 077
safety="backups/pre-restore-$(date '+%Y%m%d-%H%M%S').dump"
echo "Saving current database to $safety ..."
"${COMPOSE[@]}" exec -T db pg_dump -U wcs -d wcs --format=custom > "$safety" || die "safety dump failed; nothing changed"
[[ -s "$safety" ]] || die "safety dump is empty; nothing changed"

echo "Stopping app and backup services ..."
"${COMPOSE[@]}" stop app backup >/dev/null

echo "Restoring (single transaction) ..."
if "${COMPOSE[@]}" exec -T db pg_restore -U wcs -d wcs --clean --if-exists --no-owner \
     --single-transaction --exit-on-error < "$file"; then
  log "RESTORE OK from $file (safety copy: $safety)"
  status=0
else
  log "RESTORE FAILED from $file; database unchanged (transaction rolled back). Safety copy: $safety"
  status=1
fi

echo "Starting app and backup services ..."
"${COMPOSE[@]}" start app backup >/dev/null
exit $status
