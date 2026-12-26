# When something goes wrong

Write down the time, what you saw and what you did. Never send loan data, logs or model files outside the bank.

| What you see | Do this |
|---|---|
| The page does not open | `docker compose ps`. If a service is not *healthy*, read `docker compose logs --tail 100`. Then `docker compose up -d`. |
| *The last good batch stays in use* | Nothing is broken. Correct the export and import it again. |
| Scoring failed: *no approved model* | The credit-risk lead approves one under **Models**; then run `weekly`. |
| A red notice about a job or a backup | See OPERATE.md, "When a job fails", or BACKUP.md. |
| The server or its database is lost | Restore the newest backup (BACKUP.md). |
| *secrets/backup_key is missing* | Copy it from your safe place. Do not make a new one: the existing backups cannot be read without it. |
| The list looks wrong | Tell the credit-risk lead. Run `reproduce` for that run. If it says *DIFFERENT*, stop using the list and call EssetFirst. If it is identical, look at **Monitoring** and consider *Roll back* under **Models**. The list changes about a minute later. |
| A reason is factually wrong | Treat it as serious. Note the loan and date, stop using the list, and call EssetFirst. |
| An account is locked | It opens again after 15 minutes. If the person did not cause it, treat it as a possible attack. |
| A lost laptop or a leaked password | Block the account: `docker compose run --rm tool user block --username NAME`. Their sessions end at once. Ask an auditor to read the audit log. |
| Real borrower names or numbers in an export | Stop. Do not import. Delete the file from `exports/` and tell the data-protection officer. |
| The audit log check fails | Treat it as an attack. Keep the server on, change nothing, make a backup, and call the bank's security team. After restoring a backup, only seals noted before that backup still fit. The check stops at the first event that does not fit, so later ones may be changed too. |
| *set MIZAN_AUDIT_KEY_FILE*, *the audit key is not the one*, or *secrets/audit_key is missing* | Nobody can sign in until the right key is back. Copy `secrets/audit_key` from your backup and run `docker compose up -d --force-recreate`. Nothing was written with a wrong key, so the log is unharmed. If the file did not change, someone changed the database: treat it as an attack. |
| The browser warns about the certificate | It has expired or is not the bank's own. See INSTALL.md, step 6. |
| The disk is full | Free space outside this folder first. Never delete the `mizan_database` volume. |

**If data may have been seen by the wrong person,** run `docker compose stop web`, keep the server on, and call the
bank's security team first and EssetFirst second.
