# Back up and restore

MizanAI makes an encrypted backup of its database every 12 hours and reads each one back to check it. The files are in
`backups/` and are kept for 14 days. The first one is made a minute after the first account is created. You must do two things yourself.

## 1. Keep a copy of the keys away from this server

Copy `secrets/` and `.env` once after installing, and again after every upgrade or certificate change, to a safe place that
is **not** this server and **not** beside the backups. Without `secrets/backup_key` no backup can be read, and without
`secrets/audit_key` the audit log can no longer be checked. Nobody can make these keys again, EssetFirst included.

## 2. Send the backups to another machine

A backup on the same disk is lost with that disk. Either copy new files from `backups/` to another machine at least
twice a day with the bank's own tools, or let MizanAI write to a disk that is on another machine. For that, name the folder in
`.env` and run the installer again; it keeps everything that is there.

```
echo 'MIZAN_BACKUPS=/mnt/bank-backups/mizan' >> .env
./install.sh
docker compose run --rm backup once
```

Use a folder that holds nothing else. That disk must be connected before Docker starts, or the files end up on this server. After every restart of the server, check
that new files arrive on the other machine. From now on, "the backups folder" below means this folder.

MizanAI cannot see whether a copy reached the other machine. Check that yourself. Copy `work/` (models and reports) too,
encrypted, when it changes.

## Is it working?

An administrator sees a red notice on every page when the last backup failed or the last good one is over 20 hours old.
On the server, `docker compose run --rm tool status` says the same and exits with 1, so the bank's monitoring can run it.

| Task | Command |
|---|---|
| Make a backup now, for example before an upgrade | `docker compose run --rm backup once` |
| See what the backup service did | `docker compose logs --tail 20 backup` |

A failed backup is tried again every 10 minutes. The usual causes are a full disk and a folder the service may not write to.

## Restore on this server

```
./restore.sh mizan-20250331T060000Z.dump.enc
```

The file must be in the backups folder. The script restores it beside the database in use, checks it, and only then swaps the
two. If anything is wrong with the file, nothing changes. The page is closed for about a minute during the swap. There must be free disk
space for a second copy of the database.

Afterwards:

1. Everything entered after the backup is gone: decisions, accounts, blocks, imports. Tell the officers from which time to enter
   decisions again, block again any account blocked since, and import the latest export again.
2. Everyone signs in again.
3. Check the audit log with the last seal noted **before** the backup:
   `docker compose run --rm tool audit verify --seal SEAL`. Later seals no longer fit. Write down why, and note the new seal.
4. Delete by hand, after 14 days, the backup files that are newer than the one you restored and older than the restore.
   The restored database does not know them.
5. The replaced database is kept as `mizan_before_` and the time. When you are sure, delete it:
   `docker compose exec -T db dropdb -U mizan NAME`.

## Restore on a new server

1. Check and unpack the same version of the bundle (INSTALL.md, steps 1 and 2), but do not run it yet.
2. Copy `secrets/`, `.env` and `work/` from your safe place into the folder. Put the newest backup in the backups folder: the one
   that `MIZAN_BACKUPS` in `.env` names, or else `backups/`. If `MIZAN_BACKUPS` names a disk that this server does not have, remove that line.
3. Run `./install.sh`, then `./restore.sh FILE`.

## Practise

Restore on a spare machine before the first real import and every three months after that. Time it: the target is four hours
from the decision to restore to a working page. The restore itself takes about a minute for 10,000 loans; finding the
machine, the bundle and the keys takes the rest.

## Backups made by hand with an earlier version

Restore those as the BACKUP.md of that version says, then upgrade.
