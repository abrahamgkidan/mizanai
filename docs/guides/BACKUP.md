# Back up and restore

Release R1 does not make backups by itself. Do this daily, and always before an upgrade.

## Back up

The dump holds loan data, so encrypt it. Keep the pass phrase somewhere other than this server. Use `bash`; the first
line makes a failed dump stop everything instead of leaving a file that only looks like a backup.

```
set -o pipefail
F=mizan-$(date +%F).dump.enc
docker compose exec -T db pg_dump -U mizan -Fc mizan \
  | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass file:/root/mizan-backup-pass -out "$F" \
  && openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:/root/mizan-backup-pass -in "$F" \
  | docker compose exec -T db pg_restore -f /dev/null && echo "backup is readable: $F"
```

It counts only if it ends with *backup is readable*. Copy the file to another machine. Also keep `secrets/`, `.env`
and `work/`, encrypted and apart from the dump. Without `secrets/audit_key` the audit log can no longer be checked.

## Restore

The backup goes into a new database first. The current one is set aside, not deleted, so a bad file does no harm.

```
set -o pipefail
F=mizan-2025-03-31.dump.enc
docker compose exec -T db createdb -U mizan mizan_restored
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:/root/mizan-backup-pass -in "$F" \
  | docker compose exec -T db pg_restore -U mizan -d mizan_restored --exit-on-error && echo "restore is complete"
```

Continue only if it ends with *restore is complete*. If not, remove the attempt with
`docker compose exec -T db dropdb -U mizan mizan_restored`; the live database is untouched.

```
docker compose stop web worker
docker compose exec -T db psql -U mizan -d postgres \
  -c 'ALTER DATABASE mizan RENAME TO mizan_before' -c 'ALTER DATABASE mizan_restored RENAME TO mizan'
docker compose run --rm tool db upgrade
docker compose up -d
```

Then check the audit log with the last seal noted **before** the backup: `docker compose run --rm tool audit verify --seal SEAL`.
Later seals no longer fit, because later events are gone. Write down why, and note the new seal.

Then check one past run: `docker compose run --rm tool reproduce --run 1` must say *identical*. When you are sure,
delete the old copy: `docker compose exec -T db dropdb -U mizan mizan_before`.

Practise a restore before the first real import and every three months after that.
