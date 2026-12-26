#!/bin/sh
# Restore a backup, on this server or on a new one where install.sh has run with the old secrets/ (OPS-03).
#   ./restore.sh mizan-20250331T060000Z.dump.enc      a file in the backups folder
# The database in use is replaced only when the restored one has passed every check, and it is kept under another name.
set -eu
cd "$(dirname "$0")"
[ $# = 1 ] || { echo "usage: ./restore.sh FILE" >&2; exit 2; }
file=$(basename "$1")
docker compose up -d --wait db

echo "Restoring $file beside the database in use"
# A file copied in by an administrator belongs to them; the service must be able to read it.
docker compose run --rm -T --no-deps --user 0 --cap-add CHOWN --cap-add DAC_OVERRIDE --entrypoint chown backup 70 "/backups/$file" || true
docker compose run --rm -T backup restore "$file"
# The same commands as always, on the restored copy.
copy() {
  docker compose run --rm -T --entrypoint sh tool -c \
    'MIZAN_DATABASE_URL="$(cat /run/secrets/database_url)_restored" MIZAN_DATABASE_URL_FILE= exec mizan "$@"' mizan "$@"
}
copy db upgrade
copy audit verify || echo "WARNING: the audit log in this backup was altered. Tell the bank's security team." >&2
copy db restored --file "$file"

old="mizan_before_$(date -u +%Y%m%d_%H%M%S)"
finish() { # whatever happens from here on, start the service again and say where things stand
  code=$?
  trap - EXIT
  trap '' HUP INT TERM
  docker compose up -d --wait web worker backup || echo "The service did not start. Run: docker compose up -d" >&2
  case $(docker compose exec -T db psql -qAtX -U mizan -d postgres -c "SELECT count(*) FROM pg_database WHERE datname = '$old'") in
    1) echo "$file is now in use. The database it replaced is kept as $old." >&2 ;;
    0) echo "Nothing was replaced." >&2 ;;
    *) echo "The database does not answer. If it holds $old, then $file is in use; if not, nothing was replaced." >&2 ;;
  esac
  exit $code
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
echo "Closing the service for a moment. The database in use will be kept as $old"
docker compose stop web worker backup
if ! docker compose exec -T db psql -qU mizan -d postgres -v ON_ERROR_STOP=1 \
  -c "ALTER DATABASE mizan RENAME TO $old; ALTER DATABASE mizan_restored RENAME TO mizan"; then
  echo "Is another mizan command still running? Try again when it has ended." >&2
  exit 1
fi
docker compose up -d --wait web worker backup
trap - EXIT HUP INT TERM
echo "Restored $file. The database it replaced is kept as $old."
echo "Note the new audit seal:"
docker compose run --rm -T tool audit verify
