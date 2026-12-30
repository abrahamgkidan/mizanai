# Interface contract

This page fixes the interfaces that `SPEC.md` leaves open. `SPEC.md` wins if they differ.
The five commands in SPEC section 7 are unchanged; everything here is in addition.

## Commands

Exit code 0 is success, 2 is bad input or a rejected batch, 1 is any other failure. Errors go to stderr.

| Command | Notes |
|---|---|
| `mizan validate --data DIR --report FILE [--mapping FILE] [--max-defect-rate 0.02]` | Always writes the report and exits 0, even when the batch would be rejected. |
| `mizan train --data DIR --cutoff DATE --model DIR [--mode auto\|rules] [--mapping FILE]` | `auto` keeps the rules score unless a trained model beats it. |
| `mizan backtest`, `mizan score` | As SPEC section 7, plus `[--mapping FILE]`. Each also writes `FILE.run.json`. |
| `mizan report --data DIR --backtest FILE --from DATE --to DATE --data-end DATE --out DIR` | Writes `report.json` and `report.html`. Refuses a back-test made from other data or dates, and warns when the period overlaps training. |
| `mizan db upgrade` | Creates or migrates the database at `MIZAN_DATABASE_URL`. |
| `mizan user create --username U --role ROLE [--district D01 ...] --password-stdin` | |
| `mizan import --data DIR [--mapping FILE] [--defects FILE]` | Loads a batch into the database. Exit 2 when rejected. |
| `mizan model register --model DIR [--report FILE] [--approve-as USER --password-stdin]` | Stores a model as a candidate. A report that names no model or another one, or is not a full report, is refused. With `--approve-as`, the credit-risk lead named approves it with their own password, read from stdin; a wrong password counts towards the lock. If approval fails, the model stays a candidate and the exit code is 1. |
| `mizan monitor` | Prints the latest monitoring result. Exit 0 when there is no alert, 1 when there is one or nothing has been scored. |
| `mizan status` | Prints the alerts of `GET /alerts`, one a line, starting with `ALERT`. Exit 0 when there is none, 1 when there is one. |
| `mizan job retry --id ID` | Queues a failed job again, as `POST /jobs/{id}/retry`. Exit 1 if that is refused. |
| `mizan db restored --file NAME` | Run by `restore.sh` after a restore: ends every session and writes `restore_backup` to the audit log. |
| `mizan weekly --as-of DATE [--weeks N]` | Scores the current batch with the active model, for N weeks ending on DATE. |
| `mizan reproduce --run ID` | Rescores a past run; exit 1 if any score differs. |
| `mizan user block --username U` | Closes an account and ends its sessions. |
| `mizan audit verify [--seal SEAL]` | Checks the audit log. Prints the number of events and the current seal, exit 0. If any event was changed, added or removed outside MizanAI, or does not fit an earlier `SEAL`, prints what is wrong and exits 1. |
| `mizan worker`, `mizan serve` | Job runner and web server. `serve --workers N` runs N processes; the bundle runs three, so that one person's import does not slow the others. `serve` uses HTTPS when `MIZAN_TLS_CERT` and `MIZAN_TLS_KEY` name PEM files. |

### validate report

```json
{"defects": {"MISSING_PAID_AT": 0, "NEGATIVE_AMOUNT": 0, "ORPHAN_LOAN": 0, "RECORDED_BEFORE_PAID": 0, "DUPLICATE_PAYMENT": 0},
 "other_defects": {"INVALID_VALUE": 0, "UNKNOWN_INSTALMENT": 0, "DUPLICATE_KEY": 0},
 "rows_total": 0, "rows_defective": 0, "defect_rate": 0.0, "max_defect_rate": 0.02, "accepted": true,
 "rows": [{"table": "payments", "line": 2, "codes": ["MISSING_PAID_AT"]}]}
```

`line` is the line number in the CSV, with the header as line 1. A row can carry several codes and is counted
once in `rows_defective`. The rate is over all rows in all five tables. The batch is rejected when the rate is
strictly above the limit. For duplicates the first copy is kept and later identical copies are defective.

### Column mapping (YAML)

```yaml
files:   {loans: facilities.csv}            # optional; default <table>.csv
columns: {loans: {loan_id: ACC_NO, sector: SEC_CD}}   # contract name: lender's name
codes:   {loans: {sector: {"01": agriculture}}}       # lender's code: contract value
```

Anything not listed keeps its contract name. Extra columns in a file are ignored.

### Run record (`FILE.run.json`, and `run.json` in a model folder)

`{"kind", "data_fingerprint", "code_version", "settings", "seed", "metrics", "output_sha256"}`

## Web API

Base path `/api`. JSON. Session cookie `mizan_session` (HttpOnly, SameSite=Strict). Every POST must carry the
header `X-Mizan-Request: 1`, otherwise 403. Interactive docs are off in production.

Status codes: 401 not signed in, 403 role not allowed, 404 not found **or outside the officer's districts**,
409 conflict, 422 invalid body.

Roles: `officer`, `risk_lead`, `auditor`, `admin`.

| Call | Body or query | Response |
|---|---|---|
| `POST /auth/login` | `{username, password}` | `{username, role, districts}`; 401 on failure; 423 when locked (5 failures, 15 minutes) |
| `POST /auth/logout` | | 204 |
| `GET /auth/me` | | `{username, role, districts}` |
| `POST /auth/password` | `{current, new}` | 204, and every other session of that user ends; 403 if `current` is wrong; 422 if `new` is under 12 characters. Any signed-in role |
| `GET /worklist` | `district`, `sector`, `product`, `decision_status` (a decision value or `none`) | see below |
| `GET /loans/{loan_id}` | | see below |
| `POST /loans/{loan_id}/decisions` | `{decision, note, corrects_id?, run_id?}` | 201 with the decision entry. `run_id` is the one the loan page gave; 409 if the loan has been scored again since |
| `POST /capacity` | `{capacity}`, a whole number from 1 to 10,000 | `{capacity}`; risk lead only; written to the audit log as `set_capacity` |
| `GET /worklist/export` | `format` (`pdf` or `xlsx`), `reasons` (`en` or `am`), and the filters of `GET /worklist` | the file; same roles and districts as `GET /worklist`. See Exports |
| `GET /reports/monthly` | `month` (`2025-03`; the current month if left out) | see Monthly report; risk lead and auditor; 422 for a month in the future |
| `GET /reports/monthly/export` | `format`, `month` | the file; risk lead and auditor. See Exports |
| `POST /targets` | `{reviewed, acted, signed_by, signed_on}`: two shares above 0 and up to 1, who signed for the lender (up to 200 characters), and the date | the same; risk lead only; 422 for a date in the future; written to the audit log as `set_targets` |
| `GET /templates` | | the wording of every reason; risk lead and auditor. See Amharic reasons |
| `POST /templates/{code}` | `{amharic, approved_by, approved_on, english?}` | the item of that code; risk lead only; 404 for an unknown code; 422 for wording that breaks a rule or a date in the future; 409 if `english` is given and is not the template now in use; written to the audit log as `approve_wording` |
| `POST /templates/{code}/withdraw` | | the item of that code; risk lead only; 404 for an unknown code; 409 if no wording is approved; written to the audit log as `withdraw_wording` |
| `GET /reports/performance` | | `report.json` of the active model; 404 if there is none |
| `GET /models` | | list of `{id, kind, status, created_at, approved_by, metrics, backtest}`; risk lead and auditor. `backtest` is null when the model has no report |
| `GET /models/{id}/report` | | that model's `report.json`, whatever its status; risk lead and auditor; 404 if there is none |
| `GET /monitoring` | | see Monitoring; risk lead and auditor |
| `POST /models/{id}/approve`, `POST /models/{id}/rollback` | | `{id, status}`. See Models |
| `GET /imports` | | `{items: [{id, status, created_at, rows_total, rows_defective, defects, is_current, scoring}]}`. `scoring` is `{as_of, status, error}` of the scoring job, or null |
| `POST /imports` | multipart: files `loans`, `schedule`, `payments`, `events`, `watchlist`; form `as_of` | 201 new batch, 200 same content seen before, 422 rejected. Body is the batch item. An accepted new batch queues scoring at `as_of`. An `as_of` in the future, or one where many instalments have fallen due since the last recorded payment, is refused with 409 and nothing is stored |
| `GET /imports/{id}/defects.csv` | | CSV `table,line,codes`; admin |
| `GET /alerts` | | see Operations; admin |
| `POST /jobs/{id}/retry` | | `{id, status: "queued"}`; admin; 404 if there is no such job, 409 if it has not failed or its failure no longer matters |
| `GET /audit` | `limit` | `{items: [{id, at, actor, action, object, detail}]}` |
| `GET /audit/check` | `seal` (optional) | `{ok, events, seal, problem}`; auditor only. `problem` is null when `ok` is true; `seal` is null when it is false |
| `GET /users` | | `{items: [{username, role, districts, active}]}` |
| `POST /users` | `{username, password, role, districts}` | 201; 409 if it exists; 422 if the password is under 12 characters |
| `GET /health` | | `{status: "ok"}`; no sign-in |

Decisions: `keep_watching`, `contact_borrower`, `prepare_restructuring`, `not_a_concern`.

`GET /worklist`:

```json
{"as_of": "2025-03-31", "total_flagged": 2, "capacity": 50, "left_off": 0, "items": [
  {"rank": 1, "loan_id": "L00001", "sector": "sme", "district": "D01", "product": "term", "outstanding": 120000.0,
   "currency": "ETB", "score": 0.81, "main_reason": "...", "records_set_aside": 0, "weeks_flagged": 3, "decision_status": "none",
   "reviewed": false, "recent": [{"days_late": 0, "paid": true}, {"days_late": 12, "paid": false}]}],
 "hidden": {"count": 1, "items": [{"loan_id": "L00003", "sector": "sme", "district": "D01", "product": "term",
   "outstanding": 70000.0, "currency": "ETB", "score": 0.55, "hidden_until": "2025-04-30T08:15:00+00:00"}]},
 "insufficient_history": {"count": 1, "items": [{"loan_id": "L00002", "sector": "sme", "district": "D01",
   "product": "term", "outstanding": 90000.0, "currency": "ETB"}]}}
```

`records_set_aside` counts defective rows of that loan that were left out, so its figures may be wrong.
`decision_status` is the newest decision ever. `reviewed` says whether it answers this flag: it was made on or after the
first of the `weeks_flagged` lists, and it is not a dismissal that has ended. `progress` counts the reviewed loans of the
whole list before filters, with those dismissed against this list. The top level also holds
`"progress": {"reviewed": 0, "of": 2}`.
`recent` holds the last 12 instalments to fall due, oldest first, with the same days late as on the loan page.
For each date the list shows the run that was asked for last.

`rank` is the rank within the listed loans the user may see, before filters. Before the first run `as_of` is null.

**Hiding (REV-06).** A flagged loan is hidden while all of these hold:

- its newest decision is `not_a_concern`;
- that decision is under 30 days old, by the clock; `hidden_until` is the moment it ends;
- its score has not reached 0.15 above its score in the run the decision was made on, in any later list.

So a loan that came back for its score stays back if the score then slips. A newer decision of another kind, a
correction included, brings the loan back at once. Another `not_a_concern`, a correction included, starts the 30 days
and the score comparison again. Hiding applies to everyone.

**Capacity (REV-05).** One number for the whole bank, 50 until a risk lead changes it. A change applies at once and
earlier values are kept. After hidden loans are taken out, the `capacity` highest flagged loans in the bank form the
list. An officer sees those in their own districts, so all officers' lists together never exceed the capacity.

`left_off` counts flagged loans that are neither hidden nor within the capacity. `total_flagged` counts all flagged
loans: listed, hidden and left off. Both count only what the user may see, before filters. `hidden.items` follows the
district, sector and product filters, like `insufficient_history`, and `count` is their number.

`GET /loans/{loan_id}`:

```json
{"loan": {"loan_id", "borrower_id", "sector", "district", "product", "disbursed_at", "principal", "currency",
          "frequency_months", "instalment_count", "outstanding"},
 "as_of": "...", "run_id": 12, "status": "scored", "score": 0.81, "flagged": true,
 "reasons": [{"code", "sentence", "period", "evidence": [{"metric", "value"}]}],
 "records_set_aside": 0, "hidden_until": null,
 "timeline": [{"instalment_no", "due_date", "amount_due", "paid_in_full_at", "amount_paid", "days_late", "state"}],
 "score_history": [{"as_of", "score", "status", "flagged"}],
 "decisions": [{"id", "decision", "note", "user", "created_at", "corrects_id"}]}
```

`state` is `paid`, `part_paid`, `unpaid` or `upcoming`. The timeline shows only what was recorded by `as_of`.
`hidden_until` is set only while the loan is hidden. Decisions are listed newest first. `score` is null when history is insufficient.

## Monthly report (RPT-04)

How the weekly list was used, by the month in which each flag was first shown. Days and months are those of Ethiopia.

```json
{"month": "2025-03", "from": "2025-03-01", "to": "2025-03-31", "counted_since": "2025-02-10", "months": ["2025-03", "2025-02"],
 "lists": [{"as_of": "2025-03-03", "made_at": "2025-03-04T06:10:00+00:00", "listed": 50}],
 "flags": 23,
 "reviewed": {"days": 7, "done": 15, "of": 20, "share": 0.75, "waiting": 3, "target": 0.7, "status": "met"},
 "acted": {"days": 14, "done": 4, "of": 18, "share": 0.2222, "waiting": 5, "target": 0.25, "status": "below"},
 "districts": [{"district": "D01", "flags": 4, "reviewed": {"done": 3, "of": 4, "share": 0.75, "waiting": 0},
                "acted": {"done": 1, "of": 3, "share": 0.3333, "waiting": 1}}],
 "targets": {"reviewed": 0.7, "acted": 0.25, "signed_by": null, "signed_on": null, "set_by": null},
 "notes": ["..."]}
```

- **Lists.** Each time a list for the newest date is made, the loans on it are kept: flagged, within the review limit and
  not hidden at that moment. Of several made on one day the last one counts, together with any loan that was on an earlier
  one and got a decision between the two: the review may be what took it off. `listed` is the number on the last one.
  Scoring an older date makes no such list.
- **Flag.** A loan's first appearance on a counted list after 90 days without one, by list date, as in SPEC section 5. It
  starts when the loan was first listed that day. A loan that stays on the list for ten weeks is one flag. Its district is
  the one it had then.
- **Reviewed.** Any decision on the loan within 7 days after the flag started. **Acted on.** A decision to contact the
  borrower or prepare a restructuring within 14 days. A decision made before the flag started counts too, if it is newer
  than the counted list before (or the list on screen at the upgrade; before the very first list none counts): a loan can come onto the page between two lists,
  when the review limit is raised or another loan is hidden. A corrected entry counts at its own time but with the
  decision of its last correction.
- `of` counts the flags whose days have passed; `done` those of them that were reviewed or acted on in time; `waiting` the
  others of the month. `share` is `done / of`, to four decimals, or null when `of` is 0. `status` is `met` (at or above
  the target), `below` or `not_known`.
- **Targets.** The newest set by the credit-risk lead apply to every month. Before that, the levels at which EVALS section
  6 says to stop and investigate are used, `signed_by` is null, and a note says that nobody has signed them.
- **Upgrade.** Counting starts with the first list made after `mizan db upgrade` to this version. Loans flagged on the
  list on screen at that moment are taken as already shown. `counted_since` is the day of the first counted list, or null;
  `months` runs from its month to the current one, newest first.

No person is named or ranked in the report.

## Amharic reasons (EXP-06)

MizanAI ships a draft in Amharic of every reason. A draft is never shown with a loan. A wording is, once the risk lead
has entered who approved it: a fluent credit professional at the lender, who may correct the draft first.

`GET /templates`:

```json
{"items": [{"code": "LATE", "english": "The last three instalments were paid {last3} late on average.",
  "draft": "... {last3} ቀን ...", "amharic": null, "approved_by": null, "approved_on": null, "set_by": null,
  "example": {"english": "The last three instalments were paid 18 days late on average.", "draft": "... 18 ቀን ...", "amharic": null}}]}
```

- **Codes.** Those of the reasons (`TEMPLATES` in `mizan.reasons`), and three for the period: `PERIOD_ONE` (`{start}`),
  `PERIOD` (`{start}`, `{end}`) and `AS_OF` (`{day}`). Periods are dates of the Western calendar, written `2025-03-31`.
- **Rules for a wording.** Up to 500 characters. It has at least one Ethiopic letter, the placeholders of the English
  template, each exactly once, and no other braces. Outside the placeholders it has no digits, Western or Ethiopic. Two
  placeholders never touch, and a number has no sign (even with a space between), point or comma right before it. As in
  English, it names no cause and does not accuse or predict: words such as ምክንያት (cause), ማጭበርበር (fraud) and በእርግጠኝነት
  (certainly) are refused. In Amharic a placeholder stands for the number alone, so the wording has its own word for
  days.
- **Approval.** `approved_by` has 1 to 200 characters. The newest entry for a code counts; earlier ones are kept. It
  holds only for the English it was approved with: if a later version changes that template, the approval lapses and
  `amharic` is null again. The draft can be approved as it stands. After a withdrawal the item looks as if nothing was
  ever approved.
- **On a loan.** Each reason in `GET /loans/{loan_id}` also has `amharic` and `period_amharic`, and each item of `GET
  /worklist` has `main_reason_amharic`: null while the template has no approved wording. The numbers are exactly those
  of the English sentence. Approving or withdrawing a wording applies at once, to loans already scored as well. The
  English is always there and nothing stored with a score changes.
- **Export.** `GET /worklist/export` takes `reasons=am`: `Main reason` is then in Amharic where a wording is approved
  and in English elsewhere. `en` is the default. The audit detail has `reasons` when it is `am`.

## Exports (RPT-03)

A file holds the same figures as the page, made by the same code from one reading of the database. The response is an attachment named
`mizan-weekly-list-2025-03-31.xlsx` or `mizan-monthly-report-2025-03.pdf`. An export writes `export` to the audit log, with
the object `weekly list` or `monthly report`, and in the detail the format and the date or month, for the list also the
filters used and the number of loans. No borrower ID is in a file. Before the first list, an export is refused with 404.

- **Weekly list, XLSX.** Sheet `List` with the columns `Rank`, `Loan`, `Product`, `Main reason`, `Records left out`, `Sector`, `District`,
  `Outstanding`, `Currency`, `Weeks flagged`, `Decision`; `Hidden` with `Loan`, `Sector`, `District`, `Outstanding`, `Currency`, `Hidden until`;
  `Too little history` with `Loan`, `Sector`, `District`, `Outstanding`, `Currency`; and `About`, which
  has the date of the records, the number of flagged loans, the review limit and how many were left off, the filters, who
  exported it and when. The first row of each table holds the column names.
- **Monthly report, XLSX.** Sheets `Report` (`Measure`, `Done`, `Of`, `Share`, `Waiting`, `Target`, `Status`), `Districts` (`District`, `Flags`,
  `Reviewed`, `Reviewed of`, `Reviewed share`, `Acted on`, `Acted on of`, `Acted on share`), `Lists` (`Records as of`, `Made at`, `Loans`) and `About`.
- **PDF.** The page's tables on A4 pages, written out in full, with a page number, and who exported it and when on every page.
- A PDF of the list holds at most 2,000 loans, all tables together; above that it is refused with 422, and XLSX has them all.
- Numbers are numbers in XLSX. Text from the lender is always text, never a formula, and in XLSX exactly as it was sent. Ethiopic script is shown as such.

## Models (MLO-04, MLO-05)

A model becomes active only when a credit-risk lead approves it, and only if it has a back-test report; otherwise 409.
The approved model is used from the next scoring run.

Rollback on the active model retires it and makes the previously active one active again; 409 if there is none. If a list
exists, scoring of its date with the restored model is queued at once, so the worker brings the list back without a command.
The response also has `rescoring`, that date, or null. A model that was rolled back cannot be
approved again; train a new version. Rolling back to a model approved before reports were required stays
possible, because it was approved. If the active model changes while a list is being scored, it is scored again with the
model then active.

## Monitoring (MLO-03)

Each scoring run is checked when it is made. The model carries what it saw in its validation period (`info.reference` in
`model.json`), and the run is compared with that. A failure in monitoring never stops the list.

`GET /monitoring` describes the newest list:

```json
{"as_of": "2025-03-31", "run_id": 12, "model_id": 2, "alerts": [{"check": "inputs", "message": "..."}],
 "inputs": {"status": "alert", "loans": 1590, "limit": 0.25, "items": [{"name": "avg_days_late_last3", "shift": 0.41, "status": "alert"}], "note": null},
 "scores": {"status": "ok", "loans": 1590, "limit": 0.25, "shift": 0.02, "flagged": 25, "expected_flagged": 29.4, "note": null},
 "freshness": {"status": "ok", "last_record": "2025-03-30", "days_behind": 1, "list_age_days": 3, "note": null},
 "accuracy": {"status": "ok", "from": "2023-07-10", "to": "2024-07-01", "flags": 60, "correct_flags": 38,
              "expected_precision": 0.61, "problem_loans": 80, "caught": 45, "expected_recall": 0.52, "note": null},
 "model": {"status": "ok", "active_id": 2, "note": null},
 "history": [{"as_of": "2025-03-31", "run_id": 12, "alerts": 1, "score_shift": 0.02}]}
```

Before the first run `as_of` and the five checks are null, `alerts` and `history` are empty. `status` is `ok`, `alert` or
`not_measured`; `note` then says why. `alerts` has at least one entry for each check whose status is `alert`, and none
for the others. `history` has the shown run of each date, newest first,
up to 52, with the alerts found when it was made; the age of a list is added only to the newest. A run that was not checked
has null there, and scoring it again checks it. No loan or borrower ID appears.

- **Inputs.** For each input the population stability index against the reference, over the scored loans. Alert at 0.25 or
  more. Not measured below 120 scored loans, or when the model has no reference or was validated on fewer than 120 loans. Inputs that grow only because loans get
  older (instalments due, days since the last due date) are left out.
- **Scores.** The same index for the scores. Also an alert when flags are over three times, or under a third of, what the
  reference leads to, and differ from it by 10 or more.
- **Freshness.** Alert when the newest payment record known by `as_of` is over 7 days older than `as_of` and 5 or more
  instalments fell due since; or when `as_of` is over 10 days ago by today's date.
- **Accuracy.** Flags this model made in the list of each date, judged by the SPEC section 5 definitions once 270 days have
  passed (180 to miss, 90 to become a problem), over the latest 365 days of such lists after the model's training cut-off.
  `from` and `to` are the first and last list judged. Lists shown from another model do not count.
  Problem loans count only where this model's lists cover them: a gap of over 14 days starts a new stretch, each stretch is
  judged by itself, and the counts are added. Not measured when over 5% of the loans scored, or of those flagged, in that
  time are missing from the current batch, or when the model has no report.
  Alert when precision, or the share of problem loans flagged before the miss, is below the figure in the model's report by
  more than chance explains (99% interval). Each needs 20 cases; not measured if neither has them.

- **Model.** Alert when the newest list was made with a model that has since been rolled back, until it is scored again. A
  model approved after the list was made is no alert.

## Operations (OPS-03, OPS-04, OPS-05)

`GET /alerts` tells an administrator what needs attention:

```json
{"items": [{"kind": "job", "message": "...", "job_id": 7, "since": "2025-03-31T08:15:00+00:00"}]}
```

`kind` is one of these. `job_id` is null except for `job`. `since` is null when there never was a backup.

- **`job`**: one for each failed job that still matters. `message` holds the date to be scored and the error. A failure stops
  mattering when its date has since been scored from the current batch, by whatever means, or when its batch is no longer the current one. `since` is
  when it failed. The rescoring after a rollback belongs to no batch.
- **`queue`**: one when a job has waited over 15 minutes, because the worker is stopped or keeps failing. `since` is when
  the oldest was queued.
- **`backup`**: one when the last good backup started over 20 hours ago or there is none, or when the last attempt failed.
  `since` is the start of the last good backup.

Pages ask for `/alerts` by themselves, so it does not extend a session: 30 idle minutes still end it. The imports page asks
for news for at most 15 minutes while a job waits, and that does count as use.

No message holds a loan ID, borrower ID or password. MizanAI makes no outbound connection, so it sends no mail; the bank's own
monitoring can run `mizan status`.

**Running a job again.** A retry puts the same job back in the queue, where its waiting time starts again, and writes `retry_job` to the audit log. Of several
retries at once, one succeeds and the others get 409. Scoring a date again never makes a second run for the same batch,
model and date. A job cut short by a crash goes back to the queue by itself, and leaves nothing half done.

**Backups.** The `backup` service writes an encrypted dump of the whole database to `backups/` whenever the last
good one is over 12 hours old, reads it back in full, and only then counts it. It records each attempt in the table `backup (id, started_at,
finished_at, file, bytes, error)`; `error` is null for a good one. The row is
written when the attempt ends; one that was killed leaves none. A failed attempt is repeated after 10 minutes. After a
good backup, files that this database made over 14 days ago are deleted, but never its newest three, nor any other file.
A database without accounts is not backed up. `restore.sh FILE` restores one, on the same server or a new one, and
keeps the database it replaces.

**Targets**, on 4 vCPU and 16 GB: at most 24 hours of data lost, a restore within 4 hours, 10,000 loans scored within 10
minutes, and 95% of API calls answered within 500 ms with 20 users.

## Audit log (SEC-05)

`audit_event` holds sign-ins, sign-outs, views (a loan page, the weekly list, the performance report, the monthly report),
decisions, exports, imports, scoring runs, retried jobs, restored backups, and changes to models, users, the review limit and
the signed targets and the Amharic wording. No event holds a borrower ID, password or
session token. Loan IDs do appear, because an auditor must see which loan was opened.

- Each event carries a code (`mac`) made from its content, the event before it and a secret key. `audit_head`, one row,
  marks the last event in the same way. So a changed, inserted, reordered or deleted event is found, the newest included. Without a noted seal this
  does not hold for someone who also puts an older copy of `audit_head` back.
- The key is in the file named by `MIZAN_AUDIT_KEY_FILE`, or in `MIZAN_AUDIT_KEY`. It is never sent to the database.
  Without a key, or with a key other than the log's own, nothing is written and the command stops with an error.
- A *seal*, such as `1204-9f3a5c0e77b1d2aa`, stands for the log up to one event. A seal noted outside the server also shows
  up a log that was put back to a state before that seal, or rebuilt from before it by someone who holds the key. It says
  nothing about newer events.
- Events from before this version are sealed as they stand when `mizan db upgrade` first runs. That run ends with an `audit_sealed` event.

## Encryption (SEC-06)

`MIZAN_DATABASE_CA` names a PEM file. When it is set, every database connection uses TLS and checks the server's
certificate and name against it, or fails. Data at rest is protected by encrypting the server's disk (INSTALL.md).

## Logs (SEC-06)

What the web server, worker and database write to their logs holds no loan ID, borrower ID, username typed at sign-in,
password or session token, also when a request or job fails unexpectedly. An unexpected error is logged with its type and
the places in the code it passed through, without its message.

## Python interfaces used by tests

- `mizan.reasons.TEMPLATES`: `dict[str, str]`, template code to English format string.
- `mizan.reasons.BANNED_PHRASES`: tuple of lower-case phrases; `mizan.reasons.check_sentence(text)` raises `ValueError` if one appears.
- `mizan.api.create_app(database_url: str) -> FastAPI`.
- `mizan.source.assert_read_only(database_url)`: raises `PermissionError` if the account could change the source;
  `mizan.source.connect(database_url)` returns a SQLAlchemy connection after that check.
- `mizan.jobs.run_pending(database_url) -> int`: runs queued jobs, returns how many ran.

Test fixtures in `tests/conftest.py`: `db_url` (a fresh migrated database for each test module),
`book_dir` (300 synthetic loans, seed 7), `run_cli(*args, env=None, input=None)`, which returns a `CompletedProcess`.
`MIZAN_AUDIT_KEY` is set for all tests, commands included.
Tests that need the database skip nothing: they fail if `MIZAN_TEST_DATABASE_URL` is missing.
