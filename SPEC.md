# MizanAI specification

Version 1.0 · 25 December 2026 · Owner: EssetFirst Technologies

## 1. What we are building

MizanAI is an early warning system for lenders. Each week it reads repayment records, scores every active loan, and gives credit officers a short ranked list of loans likely to run into trouble, with reasons they can check. Officers decide what to do. MizanAI never contacts a borrower or changes a bank record.

The first customer is the Development Bank of Ethiopia (DBE), under the KAMA challenge "Trouble seen before a missed payment".

**Assumption:** MizanAI is built from scratch. If a working pipeline, model or explanation layer already exists, put it through the same evals and skip the tasks it passes.

### Releases

| Release | When | Outcome |
|---|---|---|
| R1 Demo | End of KAMA week 4 | Working MVP, back-test report and officer review |
| R2 Pilot | Three-month pilot | Weekly scoring in DBE's environment beside normal monitoring |
| R3 Production | After a signed licence | Second lender and KoFinance SACCO module |

### Not in scope

- Approving or rejecting new loan applications. This needs its own data, evals and legal review.
- Writing to bank systems, contacting borrowers, or any automatic action against a borrower.
- Real-time scoring, mobile apps, or a language model anywhere in scoring or reasons.
- Loans without a repayment schedule, such as overdrafts.

## 2. Users

| Role | Needs to |
|---|---|
| Credit officer | See assigned flagged loans, understand why, record a decision |
| Credit-risk lead | See the whole list, set capacity, approve models, read results |
| Auditor | Read decisions, model history and logs; change nothing |
| Administrator | Manage users, imports and jobs; cannot see borrower-level risk data |

## 3. Main journey

1. A read-only export or database view arrives each week.
2. MizanAI validates it and reports any defects. A bad batch is rejected and the last good one stays in use.
3. Every active loan is scored as of that date.
4. The highest-risk loans, up to the team's review capacity, form the weekly list.
5. An officer opens a loan, sees its reasons and repayment timeline, and records *keep watching*, *contact borrower*, *prepare restructuring* or *not a concern*, with a note.
6. Results are tracked: how early each flag was, and whether it was right.

## 4. Requirements

M = must, S = should. Every requirement is covered by at least one eval in `evals/evals.yaml`.

### Import

| ID | Rel | | Requirement |
|---|---|---|---|
| ING-01 | R1 | M | Import the five tables in section 6 from CSV. From R2, also from a read-only database view. |
| ING-02 | R1 | M | Detect and count, by defect code: missing payment date, negative amount, unknown loan, record dated before payment, duplicate payment. |
| ING-03 | R1 | M | Never silently repair data. Quarantine defective rows and list them in a downloadable report. |
| ING-04 | R1 | M | Importing the same file twice changes nothing. Reject a batch if over 2% of rows are defective (configurable). |
| ING-05 | R1 | M | Map a lender's column names and codes through configuration, not code. |

### Risk scoring

| ID | Rel | | Requirement |
|---|---|---|---|
| RSK-01 | R1 | M | Give every eligible loan (section 5) one row per scoring date. |
| RSK-02 | R1 | M | Score each loan from 0 to 1, ranking how likely it is that the first missed payment behind a problem loan falls in the next 180 days. Do not present the score as an exact probability. |
| RSK-03 | R1 | M | Use only facts recorded on or before the scoring date. Late-recorded payments stay invisible until recorded. |
| RSK-04 | R1 | M | Ship a transparent rules score first. Use a trained model only where it beats those rules. |
| RSK-05 | R1 | M | Return `insufficient_history` for loans with fewer than three instalments due. Show them separately; never present them as low risk. |
| RSK-06 | R1 | M | Set the flag threshold on validation data that is later than the training data. Never set it on test data. |
| RSK-07 | R1 | M | Split training, validation and test by time, leaving a gap at least as long as the outcome window. |

### Reasons

| ID | Rel | | Requirement |
|---|---|---|---|
| EXP-01 | R1 | M | Give every flag one to three reasons, each with a metric, value and period. |
| EXP-02 | R1 | M | Every number shown must equal the value recalculated from the loan's records. |
| EXP-03 | R1 | M | Build sentences from fixed templates, for example: "The last three instalments were paid 18 days late on average, up from 3." |
| EXP-04 | R1 | M | Describe repayment behaviour only. Never claim a cause, accuse the borrower or state that default is certain. |
| EXP-05 | R1 | M | Reasons must be good enough for an officer to act on. |
| EXP-06 | R2 | S | Offer Amharic templates, each approved by a fluent credit professional. |

### Review

| ID | Rel | | Requirement |
|---|---|---|---|
| REV-01 | R1 | M | Show a ranked weekly list with loan, sector, district, outstanding amount, main reason and weeks flagged. |
| REV-02 | R1 | M | Filter by district, sector, product and decision status. |
| REV-03 | R1 | M | Loan page: reasons, schedule-versus-paid timeline, score history and past decisions. |
| REV-04 | R1 | M | Record a decision, note, user and time. Corrections add a new entry; nothing is overwritten. |
| REV-05 | R2 | M | Cap the list at the team's review capacity (default 50). Show how many loans over the threshold were left off. |
| REV-06 | R2 | M | "Not a concern" hides a loan for 30 days, unless its score rises by 0.15 or more. |
| REV-07 | R1 | M | A trained officer can review a flagged loan in under five minutes. |

### Reports

| ID | Rel | | Requirement |
|---|---|---|---|
| RPT-01 | R1 | M | Report DBE's three measures: days flagged before the first missed payment; correct and unneeded flags; days ahead of the bank's watch list. |
| RPT-02 | R1 | M | Always show missed problem loans, counts behind each percentage, and the rules baseline beside the model. |
| RPT-03 | R2 | S | Export the weekly list and monthly report as PDF and XLSX. |
| RPT-04 | R2 | M | Track the share of flags reviewed and acted on, against targets DBE has signed. |

### Model operations

| ID | Rel | | Requirement |
|---|---|---|---|
| MLO-01 | R1 | M | Save data fingerprint, code version, settings, seed and metrics for every training and scoring run. |
| MLO-02 | R1 | M | Same inputs give the same scores. |
| MLO-03 | R2 | M | Monitor input drift, score drift, data freshness and realised accuracy. |
| MLO-04 | R2 | M | A model goes live only after the credit-risk lead approves its report. |
| MLO-05 | R2 | M | Roll back to the previous model in under five minutes. |

### Security and compliance

| ID | Rel | | Requirement |
|---|---|---|---|
| SEC-01 | R1 | M | Require sign-in. Individual accounts, strong password hashing, lockout and session expiry; single sign-on and multi-factor from R2. |
| SEC-02 | R1 | M | Enforce the permission table (section 8) on the server. |
| SEC-03 | R1 | M | Use read-only access to the source system. |
| SEC-04 | R1 | M | Run with no outbound internet access. No telemetry, external fonts or hosted services. |
| SEC-05 | R2 | M | Keep a tamper-evident audit log of sign-ins, views, decisions, exports, imports and model changes. |
| SEC-06 | R2 | M | Encrypt data in transit and at rest. Never log borrower identifiers or credentials. |
| SEC-07 | R1 | M | Pass dependency, secret, container and code scans. |
| SEC-08 | R2 | M | Load no real borrower data until compliance sign-off is in writing. |

### Installation and running

| ID | Rel | | Requirement |
|---|---|---|---|
| OPS-01 | R1 | M | Install from one offline bundle on a single Linux server (4 vCPU, 16 GB RAM). |
| OPS-02 | R1 | M | Provide install, operating, backup and incident guides. |
| OPS-03 | R2 | M | Daily encrypted backup. Lose at most 24 hours of data; restore within 4 hours. |
| OPS-04 | R2 | M | Failed jobs alert an administrator and can safely be run again. |
| OPS-05 | R2 | M | Score 10,000 loans in 10 minutes. 95% of API calls answer within 500 ms with 20 users. |

### More lenders

| ID | Rel | | Requirement |
|---|---|---|---|
| TEN-01 | R3 | M | Keep each lender's data, users and models fully separate. DBE keeps its own installation. |
| TEN-02 | R3 | M | Add a lender through configuration and a data adapter only. |
| TEN-03 | R3 | S | Provide a KoFinance adapter so SACCOs get early warning as an add-on. |

## 5. Definitions

These decide whether a flag counts as right. The scorer in `evals/common.py` implements them exactly.

| Term | Definition |
|---|---|
| Paid in full | Total paid on an instalment is within ETB 1 of the amount due |
| Days past due | Days since the due date of the oldest instalment not paid in full |
| Watch-list entry | 30 days past due, or the bank's own recorded entry date where available |
| Problem loan | 90 days past due, restructured or written off |
| First missed payment | Due date of the oldest unpaid instalment behind the first problem event. If none was unpaid, the event date |
| Eligible loan | Disbursed, still active, under 30 days past due, no earlier problem event |
| Alert | First flag on a loan after at least 90 days without one |
| Correct alert | First missed payment falls from 29 days before to 180 days after the alert |

**Partial payments matter.** NBE Directive SBB/90/2024 (article 2.30) treats an instalment as past due if it was not paid in full on its due date. So a borrower who pays 80% and never clears the rest is already past due from that instalment, not from a later complete miss. The definitions above follow the directive. Confirm that DBE's system counts this way.

**15 days before the watch list is too late.** The watch list starts 30 days after a missed payment. A flag must lead it by more than 30 days to arrive before the miss.

## 6. Data contract

UTF-8 CSV with a header; ISO dates; amounts in the stated currency.

| File | Columns |
|---|---|
| `loans.csv` | loan_id, borrower_id, sector, district, product, disbursed_at, principal, currency, frequency_months, instalment_count |
| `schedule.csv` | loan_id, instalment_no, due_date, amount_due |
| `payments.csv` | loan_id, instalment_no, paid_at, recorded_at, amount |
| `events.csv` | loan_id, event_type (`restructured`, `written_off`), event_date |
| `watchlist.csv` | loan_id, entered_at |

- `loan_id` and `borrower_id` are pseudonyms created by the bank. Names, phone numbers and national IDs are never imported.
- `recorded_at` is when the bank's system learned of the payment. Without it, a back-test can look better than reality. If DBE cannot supply it, assume a delay agreed with DBE and say so in every report.
- Keep the original schedule when a loan is rescheduled.
- If payments are not linked to instalments, the adapter allocates them oldest-first, and DBE must confirm that rule.

## 7. Command contract

The evals call these commands and nothing else, so the internals can change freely.

```
mizan validate --data DIR --report FILE
mizan train    --data DIR --cutoff DATE --model DIR
mizan backtest --data DIR --from DATE --to DATE --model DIR --out FILE
mizan score    --data DIR --as-of DATE --model DIR --out FILE
```

`validate` writes `{"defects": {"MISSING_PAID_AT": 0, "NEGATIVE_AMOUNT": 0, "ORPHAN_LOAN": 0, "RECORDED_BEFORE_PAID": 0, "DUPLICATE_PAYMENT": 0}}`. For duplicates, count the extra copies.

`backtest` scores every seventh day from `--from`. It and `score` write CSV:

| Column | Meaning |
|---|---|
| loan_id, as_of | One row per eligible loan and date |
| status | `scored` or `insufficient_history` |
| score | 0 to 1; 0 when history is insufficient |
| flagged | 0 or 1. Threshold result before the capacity limit; 0 when history is insufficient |
| evidence | JSON list such as `[{"metric": "avg_days_late_last3", "value": 18.33}]`; `[]` when not flagged |

Allowed evidence metrics are `avg_days_late_last3`, `avg_days_late_prev3`, `lateness_change`, `max_days_late_last6`, `split_count_last6`, `days_past_due`. `Book.facts` in `evals/common.py` is their exact definition. An unpaid instalment counts as late up to the scoring date.

## 8. Architecture

| Part | Choice | Why |
|---|---|---|
| Scoring | Python, scikit-learn gradient boosting | Suits tabular data and runs on an ordinary server |
| API | FastAPI, OpenAPI contract | Typed and easy to test |
| Database | PostgreSQL | Transactions, row security, local hosting |
| Jobs | Database-backed queue | No extra service to run |
| Screen | React and TypeScript, all assets bundled | Works offline |
| Packaging | Docker Compose, signed offline bundle | Same install in test and at the bank |

Main tables: `import_batch`, `loan`, `instalment`, `payment`, `loan_event`, `watchlist_entry`, `model_version`, `scoring_run`, `loan_score`, `reason`, `review_decision`, `app_user`, `audit_event`. Every score points to its import batch and model version.

| API | Officer | Risk lead | Auditor | Admin |
|---|---|---|---|---|
| `GET /worklist`, `GET /loans/{id}` | Assigned districts | All | All | No |
| `POST /loans/{id}/decisions` | Assigned districts | All | No | No |
| `GET /reports/performance` | No | Yes | Yes | No |
| `POST /models/{id}/approve`, `/rollback` | No | Yes | No | No |
| `GET /imports`, `POST /imports` | No | View | View | Yes |
| `GET /audit` | No | No | Yes | No |
| `GET /users`, `POST /users` | No | No | View | Yes |

## 9. Where things run

| Environment | Data | Who can access it |
|---|---|---|
| Cloud build | Synthetic only | Coding agents and engineers |
| Bank environment in Ethiopia | Real, pseudonymised | Named, approved people. **No coding agents** |

Agents build and test in the cloud. A signed bundle is then installed by people at the bank. Only totals DBE has approved may come back; loan-level data, logs and trained models stay inside.

## 10. Open decisions

Agents use the default until a person changes it here.

| # | Question | Default | Who decides |
|---|---|---|---|
| D1 | How does DBE count partial payments? | Section 5 | DBE credit risk |
| D2 | What is a problem loan? | 90 days, restructured or written off | DBE credit risk |
| D3 | How many alerts can the team review weekly? | 50 | DBE credit risk |
| D4 | Is the recording date available? | Yes | DBE IT |
| D5 | How do grace periods and seasonal repayments appear? | In the schedule | DBE IT |
| D6 | How many past problem loans exist? | Unknown; rules only if under 50 in the test period | EssetFirst, after first extract |
| D7 | Can the name MizanAI be used? | Keep as a working name | EssetFirst and counsel |

## 11. Main risks

| Risk | Response |
|---|---|
| Too few past problem loans | Ship the rules score; do not claim model accuracy |
| Quarterly loans give few signals | Report them separately; explore site-visit and sector data in R2 |
| Sudden shocks give no warning | Show missed loans openly; never promise to catch all |
| Officers act early, so a flagged loan never defaults and looks like a false alarm | Record actions; assess acted-on loans separately |
| Restructuring hides trouble | Count restructuring as a problem event |
