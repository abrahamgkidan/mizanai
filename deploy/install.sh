#!/bin/sh
# Install or upgrade MizanAI from an unpacked bundle. Needs Docker with Compose; uses no network.
#   ./install.sh
set -eu
cd "$(dirname "$0")"
# Check the bundle's signature first, as INSTALL.md step 1 says. This script cannot vouch for itself.
[ ! -e compose.override.yaml ] && [ ! -e compose.override.yml ] || { echo "Unexpected override file. Stopping." >&2; exit 1; }

docker load -q -i images.tar
if [ ! -f secrets/database_password ]; then
  umask 077
  mkdir -p secrets
  password=$(openssl rand -hex 24)
  printf '%s' "$password" > secrets/database_password
  printf 'postgresql://mizan:%s@db:5432/mizan' "$password" > secrets/database_url
  umask 022
fi
# The folder stays closed to other accounts on this server; inside the containers the app user can read its secret.
chmod 700 secrets
chmod 444 secrets/database_password secrets/database_url
mkdir -p exports work
chown 10001 work 2>/dev/null || chmod 777 work

docker compose up -d db --wait
docker compose run --rm tool db upgrade
docker compose up -d --wait web worker
echo "MizanAI is running at http://${MIZAN_LISTEN:-127.0.0.1:8000}"
