#!/bin/sh
# E-OPS-02 against an installed bundle, after check_offline.sh: speed, a failed job, and a restore after losing everything.
#   scripts/check_operations.sh INSTALL_DIR BOOK_DIR      BOOK_DIR: a synthetic book of 10,000 loans
# For a test installation only. It deletes the database, and restores it from the backup.
set -eu
here=$(dirname "$(realpath "$0")"); book=$(realpath "$2"); cd "$1"
[ "$(docker compose exec -T db psql -U mizan -Atc "SELECT count(*) FROM app_user WHERE username NOT IN ('lead', 'officer')")" = 0 ] \
  || { echo "This installation is in use. The check deletes its database; use a fresh one." >&2; exit 1; }
run() { docker compose run --rm -T tool "$@"; }
sql() { docker compose exec -T db psql -qU mizan -v ON_ERROR_STOP=1 -Atc "$1"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
until_is() { # WANT SECONDS SQL
  n=0; while [ "$(sql "$3")" != "$1" ]; do n=$((n + 1)); [ $n -le "$2" ] || fail "waited $2 s for: $3"; sleep 1; done
}
no_leaks() { # E-SEC-03, before the containers and their logs are gone
  if docker compose logs --no-color | grep -nE '[LB][0-9]{5}|offline-check-|PGDMP'; then fail "loan data or a password in the logs"; fi
}
admin=offline-check-admin

echo "== 10,000 loans"
cp "$book"/*.csv exports/
run import --data /exports
start=$(date +%s); run weekly --as-of 2025-03-31; took=$(($(date +%s) - start))
loans=$(sql "SELECT count(*) FROM loan l JOIN import_batch b ON b.id = l.batch_id WHERE b.is_current")
echo "scored a book of $loans loans in $took s"
[ "$loans" -ge 10000 ] && [ "$took" -le 600 ] || fail "10,000 loans must be scored within 10 minutes"

echo "== 20 people at once"
echo "$admin" | run user create --username admin --role admin --password-stdin
ADMIN=admin ADMIN_PASSWORD=$admin python3 "$here/load_test.py" --seconds "${SECONDS_OF_LOAD:-60}"

echo "== a job that fails"
until_is t 120 "SELECT count(*) > 0 FROM backup WHERE error IS NULL" # made by the service itself
run status || fail "there should be nothing to report"
sql "ALTER TABLE reason RENAME TO reason_away"
sql "INSERT INTO job (kind, payload) VALUES ('score', '{\"as_of\": \"2025-04-07\"}')"
until_is failed 60 "SELECT status FROM job ORDER BY id DESC LIMIT 1"
run status > status.txt || true
cat status.txt; grep -q "^ALERT job" status.txt || fail "a failed job raised no alert"
sql "ALTER TABLE reason_away RENAME TO reason"
job=$(sql "SELECT max(id) FROM job")
run job retry --id "$job"
until_is done 60 "SELECT status FROM job WHERE id = $job"
run status || fail "the alert should be gone"

echo "== a worker that is killed halfway"
# A lock holds the scoring still while its worker is killed.
docker compose exec -T db psql -qU mizan -c "BEGIN; LOCK TABLE reason; SELECT pg_sleep(90)" >/dev/null 2>&1 &
until_is 1 15 "SELECT count(*) FROM pg_stat_activity WHERE query LIKE '%pg_sleep(90)%' AND pid <> pg_backend_pid()"
sql "INSERT INTO job (kind, payload) VALUES ('score', '{\"as_of\": \"2025-04-14\"}')"
until_is t 60 "SELECT count(*) > 0 FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND query LIKE '%reason%'"
docker compose kill -s KILL worker
sql "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE query LIKE '%pg_sleep(90)%' AND pid <> pg_backend_pid()" >/dev/null
wait || true
[ "$(sql "SELECT status FROM job ORDER BY id DESC LIMIT 1")" = queued ] || fail "the job was lost"
until_is 0 30 "SELECT count(*) FROM scoring_run WHERE as_of = '2025-04-14'"
docker compose up -d --wait worker
until_is done 60 "SELECT status FROM job ORDER BY id DESC LIMIT 1"
[ "$(sql "SELECT count(*) FROM scoring_run WHERE as_of = '2025-04-14'")" = 1 ] || fail "not exactly one run"
echo "the next worker finished it"

echo "== everything is lost"
docker compose run --rm -T backup once
file=$(sql "SELECT file FROM backup WHERE error IS NULL ORDER BY id DESC LIMIT 1")
inside() { docker compose run --rm -T --no-deps --user 0 --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER --entrypoint sh backup -c "cd /backups && $1"; }
inside "[ \"\$(head -c 8 $file)\" = Salted__ ] && ! grep -aq PGDMP $file" || fail "the backup is not encrypted"
seal=$(run audit verify | sed -n 's/^seal: //p')
count="SELECT (SELECT count(*) FROM loan) || ' ' || (SELECT count(*) FROM payment) || ' ' || (SELECT count(*) FROM loan_score) || ' ' || (SELECT count(*) FROM review_decision)"
before=$(sql "$count")
no_leaks
docker compose down -v
# As when an administrator brings an old copy to a new server.
inside "chown 0 $file && chmod 600 $file && touch -d '2020-01-01 00:00' $file"
start=$(date +%s)
./install.sh
./restore.sh "$file"
took=$(($(date +%s) - start))
[ "$(sql "$count")" = "$before" ] || fail "the restored database is not the same"
[ "$(sql "SELECT count(*) FROM app_session")" = 0 ] || fail "sessions came back"
run audit verify --seal "$seal"
run reproduce --run "$(sql "SELECT max(id) FROM scoring_run")"
echo "restored $(du -h "backups/$file" | cut -f1) on an empty server in $took s"
[ "$took" -le 14400 ] || fail "a restore must take under 4 hours"
no_leaks
echo "PASS: speed, job recovery and restore"
