# When something goes wrong

Write down the time, what you saw and what you did. Never send loan data, logs or model files outside the bank.

| What you see | Do this |
|---|---|
| The page does not open | `docker compose ps`. If a service is not *healthy*, read `docker compose logs --tail 100`. Then `docker compose up -d`. |
| *The last good batch stays in use* | Nothing is broken. Correct the export and import it again. |
| Scoring failed: *no approved model* | The credit-risk lead approves one under **Models**; then run `weekly`. |
| The list looks wrong | Tell the credit-risk lead. Run `reproduce` for that run. If it says *DIFFERENT*, stop using the list and call EssetFirst. If it is identical, consider *Roll back* under **Models**, then run `weekly` for the same date, or the old list stays up. |
| A reason is factually wrong | Treat it as serious. Note the loan and date, stop using the list, and call EssetFirst. |
| An account is locked | It opens again after 15 minutes. If the person did not cause it, treat it as a possible attack. |
| A lost laptop or a leaked password | Block the account: `docker compose exec db psql -U mizan -c "UPDATE app_user SET active = false WHERE username = 'NAME'"`. Their sessions end at once. Ask an auditor to read the audit log. |
| Real borrower names or numbers in an export | Stop. Do not import. Delete the file from `exports/` and tell the data-protection officer. |
| The audit log check fails | Treat it as an attack. Keep the server on, change nothing, make a backup, and call the bank's security team. A changed or lost `secrets/audit_key`, or a restored backup, gives the same message: check those first. |
| *set MIZAN_AUDIT_KEY_FILE* | `secrets/audit_key` is missing or empty. Put it back from your copy. Do not make a new one: the old log would no longer fit. |
| The browser warns about the certificate | It has expired or is not the bank's own. See INSTALL.md, step 6. |
| The disk is full | Free space outside this folder first. Never delete the `mizan_database` volume. |

**If data may have been seen by the wrong person,** run `docker compose stop web`, keep the server on, and call the
bank's security team first and EssetFirst second.
