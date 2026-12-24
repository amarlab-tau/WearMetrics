#!/bin/sh
# Postgres backups for the production stack. Runs inside the `backup` service (postgres:17-alpine).
#
#   backup.sh loop   # default: back up now if none in the last 20 h, then every day at $BACKUP_TIME
#   backup.sh once   # one backup now (e.g. `docker compose exec backup /bin/sh /scripts/backup.sh once`)
#
# Each run: pg_dump (custom format) -> .partial -> verified with pg_restore --list -> renamed to
# wcs-YYYYMMDD-HHMMSS.dump. Then old backups are pruned: a file is deleted only if it is older than
# $BACKUP_RETENTION_DAYS days AND not among the newest $BACKUP_RETENTION_DAYS files, so failed
# nights never leave you with nothing. Results go to stdout (docker logs) and $BACKUP_DIR/backup.log.
set -u
umask 077   # backups contain patient data: owner-only permissions

DIR="${BACKUP_DIR:-/backups}"
RET="${BACKUP_RETENTION_DAYS:-30}"
AT="${BACKUP_TIME:-02:30}"
LOG="$DIR/backup.log"

log() {
  line="$(date '+%Y-%m-%dT%H:%M:%S%z') $*"
  echo "$line"
  echo "$line" >> "$LOG" 2>/dev/null || echo "$(date) WARNING: cannot write $LOG" >&2
}

run_backup() {
  mkdir -p "$DIR" || { log "FAILED: cannot create $DIR"; return 1; }
  ts="$(date '+%Y%m%d-%H%M%S')"
  final="$DIR/wcs-$ts.dump"
  tmp="$final.partial"
  err="$DIR/.last_error"
  start=$(date +%s)
  if pg_dump --format=custom --file="$tmp" 2>"$err" && pg_restore --list "$tmp" >/dev/null 2>>"$err"; then
    mv "$tmp" "$final"
    size=$(du -h "$final" | cut -f1)
    log "OK backup $final ($size, $(( $(date +%s) - start ))s)"
    date '+%Y-%m-%dT%H:%M:%S%z' > "$DIR/.last_success"
    rm -f "$err"
    prune
    return 0
  else
    rm -f "$tmp"
    log "FAILED backup at $ts: $(tr '\n' ' ' < "$err" | cut -c1-500)"
    date '+%Y-%m-%dT%H:%M:%S%z' > "$DIR/.last_failure"
    return 1
  fi
}

prune() {
  # newest first by modification time; the newest $RET files are never candidates
  ls -1t "$DIR"/wcs-*.dump 2>/dev/null | tail -n +"$((RET + 1))" | while read -r f; do
    if [ -n "$(find "$f" -mtime +"$((RET - 1))" 2>/dev/null)" ]; then
      rm -f "$f" && log "pruned $f (older than $RET days)"
    fi
  done
}

seconds_until() {   # seconds from now until the next HH:MM (local time of the container)
  h=${1%%:*}; m=${1##*:}
  set -- $(date '+%H %M %S')
  now=$(( ${1#0} * 3600 + ${2#0} * 60 + ${3#0} ))
  target=$(( ${h#0} * 3600 + ${m#0} * 60 ))
  s=$(( (target - now + 86400) % 86400 ))
  [ "$s" -eq 0 ] && s=86400
  echo "$s"
}

case "${1:-loop}" in
  once)
    run_backup
    ;;
  loop)
    trap 'log "backup service stopping"; exit 0' TERM INT
    log "backup service started: daily at $AT ($TZ), keeping $RET days, into $DIR"
    if [ -z "$(find "$DIR/.last_success" -mmin -1200 2>/dev/null)" ]; then
      log "no backup in the last 20 h: taking one now"
      run_backup
    fi
    while true; do
      s=$(seconds_until "$AT")
      log "next backup in $((s / 3600))h$(((s % 3600) / 60))m"
      sleep "$s" & wait $!
      run_backup
    done
    ;;
  *)
    echo "usage: $0 [loop|once]" >&2
    exit 2
    ;;
esac
