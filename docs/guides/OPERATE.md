# Run MizanAI each week

## The weekly routine

1. **Administrator:** open **Imports**, press *Import files*, choose the five CSV files and the date they describe, and press *Import batch*.
2. Read the result.
   - *In use:* the batch was accepted. Scoring starts by itself and usually ends within a minute.
   - *Rejected:* over 2% of rows are defective. Nothing changed and the last good batch is still in use. Download the
     defect list, send it to whoever makes the export, and import a corrected file.
3. Check that the batch says *Scored*. If scoring fails, a red notice on every page says so. See "When a job fails" below.
4. **Officers:** press *Start review* on **Weekly list**. It opens the first loan not yet reviewed, and *Next loan* leads on. Keys 1 to 4
   choose a decision; anyone can turn them off by clicking their name at the top.

Importing the same files twice does nothing. The date must not be in the future or much later than the export:
if ten or more instalments fell due after the last recorded payment, over 14 days earlier, scoring is refused, because
payments made since would look missed.

## What the defects mean

| Code | Meaning |
|---|---|
| Missing paid at | A payment has no payment date |
| Negative amount | An amount is below zero |
| Orphan loan | The row's loan is not in `loans.csv` |
| Recorded before paid | The recording date is earlier than the payment date |
| Duplicate payment | An identical copy of an earlier row; the first copy is kept |
| Invalid value | A date, number or code cannot be read |
| Unknown instalment | The payment's instalment is not in the schedule |
| Duplicate key | The same loan or instalment appears twice |

Defective rows are set aside, never corrected. A loan that lost a row carries a warning on the list and on its page,
because a payment that was left out can look like a missed one.

## When a job fails

A red notice at the top of every administrator page says what needs attention. MizanAI sends no mail, because it may not connect to
anything outside. So look at the page each day, or let the bank's monitoring run `docker compose run --rm tool status`
every hour; it exits with 1 when there is something to report.

| Notice | Do this |
|---|---|
| *Scoring of ... failed* | Read the message and fix the cause. Then press *Run again*. That is always safe: it never makes a second list for the same data. |
| ... and the message is one word, such as *OperationalError* | The cause was technical. Press *Run again*. If it fails again, read `docker compose logs --tail 100 worker`. |
| *A job has waited over 15 minutes* | The worker is stopped or keeps crashing. Run `docker compose up -d worker` and read its log. The job starts by itself. |
| *There is no backup yet*, *... over 20 hours old*, *The last backup failed* | See BACKUP.md. |

A notice about scoring goes away once that date has been scored or a newer batch is in use.

## Check the audit log

Every week, and after any incident, an auditor opens **System**, then **Audit log**, enters the seal noted last time and presses *Check the
log*. The check finds events that were changed, added or removed in the database. Write the new seal down **outside this
server**, with the date. Without an earlier seal, a log put back to an older state cannot be told from a whole one.

The same on the server: `docker compose run --rm tool audit verify --seal 1204-9f3a5c0e77b1d2aa`.

A seal protects the events **up to that seal**. Someone who controls the database and kept an older copy can put newer events
back to that copy unseen, so check often. Someone with full control of the server also holds the key in `secrets/audit_key`
and could rebuild the newer part of the log.

Right after the first install, or the upgrade to this version, note the first seal and the number and date of the *Audit sealed* event. If
that event later has another number or date, or there is a second one, the log was signed again. That is right only after
restoring a backup from before this version.

## Useful commands

Run these in the installation folder.

| Task | Command |
|---|---|
| Is it running? | `docker compose ps` |
| Messages | `docker compose logs --tail 100 web worker` |
| Does anything need attention? | `docker compose run --rm tool status` |
| Run a failed job again | `docker compose run --rm tool job retry --id 7` |
| Score again | `docker compose run --rm tool weekly --as-of 2025-03-31` |
| Prove a past run | `docker compose run --rm tool reproduce --run 12` |
| Stop, start | `docker compose stop`, `docker compose up -d` |

## Reading the list

- Select a loan to open it. An empty *Decision* column means nobody has reviewed the loan yet.
- Rank and score put loans in order. They are not a probability of default.
- *Too little history* means fewer than three instalments were due. The risk is unknown, not low.
- A decision cannot be edited. To correct one, record a new decision and choose the entry it corrects.

## The review limit

The list holds the highest-ranked flagged loans across the bank, up to a limit. It starts at 50. The credit-risk lead
changes it with *Change limit* on **Weekly list**. The change applies at once and is in the audit log. The page always
says how many flagged loans were left off. Officers see the listed loans in their own districts.

## Export the list or the monthly report

*Export* on **Weekly list** and **Monthly report** saves what the page shows as PDF or Excel, with the filters chosen.
Officers get only their own districts. Each export is in the audit log. Above 2,000 loans only Excel works.

An exported file is loan data outside MizanAI: nobody can see who opens it. Keep it on the bank's own machines, do not mail it outside,
and delete it when it is no longer needed.

## Amharic reasons

MizanAI has a draft in Amharic of each reason. **The drafts have not been checked by a fluent speaker**, and officers never see them.

1. Ask a fluent credit professional to go through the page **Amharic** (under **System**): is it correct, clear and polite, and does it say the same as the English?
   It must not name a cause, accuse or predict. Ask also whether the bank has its own word for an instalment; the drafts say የብድር ክፍያ.
2. Have them approve every wording in writing, corrections included. Keep that paper.
3. The credit-risk lead opens each reason, corrects the wording where asked, enters who approved it and when, and presses *Approve wording*.

From then on a language choice on the weekly list and the loan page offers አማርኛ. Exports follow that choice. A reason without an approved wording
stays in English. *Withdraw* takes a wording away at once. Numbers come from the English sentence, so both languages always show the same.
If a new version of MizanAI changes the English of a reason, its Amharic must be approved again. This version shortens two:
the ones that begin "The last three instalments are". Lists made before the upgrade keep the old English until they are scored again.

Only the reasons are in Amharic, not the rest of the page. Dates are in the Western calendar and say so (እ.ኤ.አ.).

## Loans marked not a concern

*Not a concern* hides a flagged loan from everyone's list for 30 days, and the next loan takes its place. It comes back
sooner if its score rises by 0.15 or more, or if someone records a different decision. Hidden loans are listed at the
foot of **Weekly list** with their return dates. Recording *Not a concern* again, even to correct a note, starts the 30
days again.

- Scores stop at 1, so a loan dismissed with a score above 0.85 stays hidden for the full 30 days.
- After a new model goes live or a roll back, scores may not be comparable with earlier ones. Look through the hidden
  loans that week.

## Models

The credit-risk lead opens the model's report on **Models** and approves it there. A model without a report cannot be
approved. The next scoring run uses the new model.

*Roll back* returns to the model that was active before it. The newest list is then scored again with that model, which
takes about a minute. If it does not happen, **Weekly list** and **Monitoring** show an alert that says what to run.

## Monthly report

**Monthly report**, under **Reports**, shows the credit-risk lead and the auditor whether the list is used: how many new flags were reviewed within 7 days,
and how many led to contact with the borrower or a restructuring within 14 days.

- A loan that stays on the list for weeks counts once. It counts again only after 90 days off the list.
- *Waiting* flags are still within their time and are not in the share. So a month's figures are final two weeks after it ends.
- Counting starts with the first list made after this version is installed.
- A figure below target is a question, not a verdict: ask whether the reasons are clear and whether the team has time for so many.

**Targets.** DBE decides them (EVALS.md, sections 4 and 6). Until someone has signed, the report uses 70% reviewed and 25% acted on, the
levels at which the pilot plan says to stop and investigate, and says that they are not signed. When they are signed, the credit-risk
lead enters them with *Enter signed targets*. They then apply to every month, earlier ones included.

The pilot plan's other measures are not in this report: reports that a reason is wrong, weekly runs that were late, and
scores changed by late records. Keep them by hand.

## Monitoring

Every scoring run is checked. An alert shows on **Weekly list** for the credit-risk lead and the auditor; **Monitoring**, under
**Models**, has the details. `docker compose run --rm tool monitor` prints the same and exits with 1 on an alert, for the bank's own
monitoring tools.

| Alert | What it means and what to do |
|---|---|
| Inputs or scores have moved | The loans no longer look like those the model learned from. First check the export: a changed code, a missing file, late recording. If the change is real, train a new model on recent data. |
| Far more or fewer flags than expected | The same. Until it is explained, treat the ranking with care. |
| The data is old | Import this week's export. |
| Past flags were right less often than the report says | Train and approve a new model, or roll back. |

- *Not measured* is not good news; it means nobody knows. Fewer than 120 scored loans are too few to compare.
- Keep finished, restructured and written-off loans in the weekly export. Without them nobody can tell whether past flags
  were right.
- Whether a flag was right is known only 270 days later. In the first nine months this check says *Not measured*. Scoring
  past weeks with `weekly --weeks` helps only if the model's training cut-off is more than 270 days ago.
- A model trained before this version cannot be compared. Train and approve a new one.

## Not in this release

No single sign-on. It comes later in R2.
