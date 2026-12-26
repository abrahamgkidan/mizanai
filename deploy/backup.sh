#!/bin/sh
# Runs in the backup service (OPS-03).
#   backup             make a backup whenever one is due
#   backup once        make one now
#   backup restore F   put file F into the new database mizan_restored; see restore.sh
set -eu
set -o pipefail
umask 077
export PGHOST="${PGHOST:-db}" PGUSER=mizan PGDATABASE=mizan PGCONNECT_TIMEOUT=10
export PGSSLMODE=verify-full PGSSLROOTCERT=/run/secrets/database_cert
PGPASSWORD=$(cat /run/secrets/database_password); export PGPASSWORD
cd /backups
key="-aes-256-cbc -pbkdf2 -iter 600000 -pass file:/run/secrets/backup_key"
sql() { psql -qAtX -v ON_ERROR_STOP=1 "$@"; }

once() {
  began=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  file="mizan-$(date -u +%Y%m%dT%H%M%SZ).dump.enc"
  error=
  # shellcheck disable=SC2086
  if ! pg_dump -Fc --no-owner | openssl enc $key -salt -out "$file.part"; then
    error="the backup could not be written"
  elif ! openssl enc -d $key -in "$file.part" | pg_restore -f /dev/null; then
    error="the backup could not be read back"
  elif ! mv "$file.part" "$file"; then
    error="the backup could not be saved"
  fi
  if [ -n "$error" ]; then rm -f "$file.part"; size=; else size=$(stat -c %s "$file"); fi
  sql -v b="$began" -v f="$file" -v s="$size" -v e="$error" <<'SQL' || error="${error:-the backup could not be recorded}"
INSERT INTO backup (started_at, finished_at, file, bytes, error)
VALUES (:'b', clock_timestamp(), :'f', nullif(:'s', '')::bigint, nullif(:'e', ''));
SQL
  if [ -n "$error" ]; then rm -f "$file"; echo "backup failed: $error" >&2; return 1; fi
  # Only files that this database made itself, and never the newest three: another file here may be waiting to be restored.
  sql -c "SELECT file FROM backup WHERE error IS NULL AND started_at < now() - interval '14 days'
          AND id NOT IN (SELECT id FROM backup WHERE error IS NULL ORDER BY started_at DESC LIMIT 3)" |
    while read -r old; do case "$old" in */*) ;; mizan-*.dump.enc) rm -f "$old" ;; esac; done || true
  echo "backup is complete and readable: $file, $size bytes"
}

case "${1:-}" in
  "")
    trap 'exit 0' TERM INT
    while :; do
      find . -maxdepth 1 -name 'mizan-*.dump.enc.part' -mtime +0 -delete || true # left by a stop halfway, over a day ago
      # Due: no good one in 12 hours, or the last attempt failed. Then at most one attempt in 10 minutes. A database without
      # accounts is new and holds nothing yet. A start in the future comes from a clock that was wrong, and does not count.
      due=$(sql <<'SQL'
WITH past AS (SELECT * FROM backup WHERE started_at <= now())
SELECT EXISTS (SELECT 1 FROM app_user)
  AND NOT EXISTS (SELECT 1 FROM past WHERE started_at > now() - interval '10 minutes')
  AND (NOT EXISTS (SELECT 1 FROM past WHERE error IS NULL AND started_at > now() - interval '12 hours')
       OR (SELECT error IS NOT NULL FROM past ORDER BY started_at DESC, id DESC LIMIT 1));
SQL
      ) || due=
      pause=60
      [ "$due" != t ] || once || pause=600
      sleep $pause & wait $!
    done ;;
  once) once ;;
  restore)
    file=$(basename "${2:?which file?}")
    [ -f "$file" ] || { echo "there is no $file in the backups folder" >&2; exit 1; }
    [ -r "$file" ] || { echo "$file may not be read by the backup service. Run: chown 70 $file" >&2; exit 1; }
    sql -d postgres -c 'DROP DATABASE IF EXISTS mizan_restored WITH (FORCE)' -c 'CREATE DATABASE mizan_restored'
    # shellcheck disable=SC2086
    openssl enc -d $key -in "$file" | pg_restore -d mizan_restored --no-owner --exit-on-error || {
      echo "$file could not be restored: it is damaged, or secrets/backup_key is not the key it was made with." >&2
      sql -d postgres -c 'DROP DATABASE mizan_restored WITH (FORCE)'; exit 1; } ;;
  *) echo "usage: backup [once | restore FILE]" >&2; exit 2 ;;
esac
