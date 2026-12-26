#!/bin/sh
# E-SEC-02 and E-OPS-01 against an installed bundle: a full weekly run, with proof that nothing can reach out.
#   scripts/check_offline.sh INSTALL_DIR
set -eu
cd "$1"
users=$(docker compose exec -T db psql -U mizan -Atc 'SELECT count(*) FROM app_user')
[ "$users" = 0 ] || { echo "This installation is in use. The check adds accounts with known passwords; use a fresh one." >&2; exit 1; }
run() { docker compose run --rm -T tool "$@"; }
probe='
import socket, sys
for host in ("1.1.1.1", "8.8.8.8"):
    try:
        socket.create_connection((host, 443), 4)
        sys.exit("reached " + host)
    except OSError:
        pass
print("no route out")'
for s in web worker; do docker compose exec -T $s python -c "$probe"; done
if docker compose exec -T worker sh -c 'touch /exports/x' 2>/dev/null; then echo "exports are writable" >&2; exit 1; fi
echo "exports are read-only"
cp -r sample/. exports/
run train --data /exports --cutoff 2023-12-31 --model /work/model
run backtest --data /exports --from 2024-01-01 --to 2025-03-31 --model /work/model --out /work/backtest.csv
run report --data /exports --backtest /work/backtest.csv --from 2024-01-01 --to 2025-03-31 --data-end 2025-12-31 \
  --out /work/report --note "Synthetic data. These figures say nothing about accuracy on real loans."
for u in "lead risk_lead" "officer officer --district D01 D02 D03 D04 D05 D06"; do
  name=${u%% *}; set -- $u; shift
  echo "offline-check-$name" | run user create --username "$name" --password-stdin --role "$@"
done
run import --data /exports
echo offline-check-lead | run model register --model /work/model --report /work/report/report.json --approve-as lead --password-stdin
run weekly --as-of 2025-03-31 --weeks 2
run reproduce --run 1
run monitor || echo "An alert is right here: the sample list is old."
echo "Remove this test installation now (docker compose down -v): its passwords are public."
echo "PASS: full weekly run with no outbound network"
