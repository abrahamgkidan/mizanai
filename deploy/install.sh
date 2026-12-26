#!/bin/sh
# Install or upgrade MizanAI from an unpacked bundle. Needs Docker with Compose; uses no network.
#   ./install.sh
set -eu
cd "$(dirname "$0")"
# Check the bundle's signature first, as INSTALL.md step 1 says. This script cannot vouch for itself.
[ ! -e compose.override.yaml ] && [ ! -e compose.override.yml ] || { echo "Unexpected override file. Stopping." >&2; exit 1; }

docker load -q -i images.tar
# Each secret is made once. An upgrade adds only those that are missing.
umask 077
mkdir -p secrets
if [ ! -s secrets/audit_key ]; then
  if [ -f secrets/database_cert ]; then
    echo "secrets/audit_key is missing. Put it back from your copy: the audit log cannot be checked with a new one." >&2
    exit 1
  fi
  key=$(openssl rand -hex 32) # first into a variable, so a failure leaves no empty file
  printf '%s\n' "$key" > secrets/audit_key
fi
backups=${MIZAN_BACKUPS:-$(sed -n 's/^MIZAN_BACKUPS=//p' .env 2>/dev/null | tail -n 1 | sed 's/[[:space:]]#.*//; s/[[:space:]]*$//' | tr -d "\"'")}
backups=${backups:-./backups}
if [ ! -s secrets/backup_key ]; then
  if ls "$backups"/*.dump.enc >/dev/null 2>&1; then
    echo "secrets/backup_key is missing. Put it back from your copy: the files in $backups cannot be read without it." >&2
    exit 1
  fi
  key=$(openssl rand -hex 32)
  printf '%s\n' "$key" > secrets/backup_key
fi
if [ ! -f secrets/database_password ]; then
  password=$(openssl rand -hex 24)
  printf '%s' "$password" > secrets/database_password
  printf 'postgresql://mizan:%s@db:5432/mizan' "$password" > secrets/database_url
fi
certificate() { # NAME DAYS HOSTS: a self-signed certificate
  [ ! -f "secrets/$1_cert" ] || return 0
  said=$(openssl req -batch -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days "$2" \
    -subj "/CN=MizanAI $1" -addext "subjectAltName=$3" -addext "keyUsage=critical,digitalSignature,keyCertSign" \
    -keyout "secrets/$1_key" -out "secrets/$1_cert" 2>&1) || { echo "cannot make the $1 certificate: $said" >&2; exit 1; }
}
certificate database 3650 DNS:db
host=$(hostname 2>/dev/null || true)
certificate web 825 "DNS:localhost,IP:127.0.0.1${host:+,DNS:$host}"
umask 022
# The folder stays closed to other accounts on this server; inside the containers the app user can read its secret.
chmod 700 secrets
chmod 444 secrets/*
mkdir -p exports work "$backups"
chown 10001 work 2>/dev/null || chmod 777 work

encrypted() { # is this folder on a dm-crypt (LUKS) disk?
  from=$(findmnt -no SOURCE -T "$1" 2>/dev/null) && lsblk -nso TYPE "${from%%\[*}" 2>/dev/null | grep -q crypt
}
for folder in "$(docker info -f '{{.DockerRootDir}}')" "$PWD"; do
  encrypted "$folder" || echo "WARNING: $folder does not seem to be on an encrypted disk. Load no real data before you read INSTALL.md, 'Encrypt the disk'." >&2
done

# Recreated, so that they read the files now in secrets/.
docker compose up -d --force-recreate db --wait
docker compose run --rm tool db upgrade
# The backup service must be able to write there, and to read backups that somebody copied in. Other files are left alone.
docker compose run --rm -T --no-deps --user 0 --cap-add CHOWN --cap-add DAC_OVERRIDE --entrypoint sh backup \
  -c "chown 70 /backups && find /backups -maxdepth 1 -name 'mizan-*.dump.enc' -exec chown 70 {} +" ||
  echo "WARNING: the backup service may not own $backups. Look at 'tool status' in an hour." >&2
docker compose up -d --force-recreate --wait web worker backup
echo "Keep a copy of secrets/ away from this server. Without it a backup cannot be restored."
echo "MizanAI is running at https://${MIZAN_LISTEN:-127.0.0.1:8000}"
