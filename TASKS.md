# Task plan

Tasks with all dependencies merged can run in parallel. Test each against the evals named.

## R1: KAMA demo

| Task | Build | Requirements | Needs | Evals |
|---|---|---|---|---|
| T-01 | Repository, CI, Docker Compose, scans, `mizan` command shell | SEC-07 | none | E-SEC-04 |
| T-02 | Database schema and migrations; run records | MLO-01 | T-01 | E-MLO-01 |
| T-03 | Validate and import; defect report; column mapping | ING-01, ING-02, ING-03, ING-04, ING-05 | T-02 | E-DATA-01, E-ING-01 |
| T-04 | As-of features, eligibility and outcome labels | RSK-01, RSK-03, RSK-05 | T-03 | E-LEAK-01, E-COV-01 |
| T-05 | Rules score and `backtest`/`score` commands | RSK-04 | T-04 | E-LEAK-01, E-COV-01 |
| T-06 | Trained model, time split, threshold, repeatable runs | RSK-02, RSK-06, RSK-07, MLO-02 | T-05 | E-MOD-01, E-MLO-01 |
| T-07 | Reasons and English templates | EXP-01, EXP-02, EXP-03, EXP-04 | T-05 | E-EXP-01, E-EXP-02 |
| T-08 | Sign-in, roles, permission checks | SEC-01, SEC-02 | T-02 | E-SEC-01 |
| T-09 | API for list, loan page and decisions | REV-02, REV-04 | T-07, T-08 | E-REV-01, E-SEC-01 |
| T-10 | Review screens | REV-01, REV-03 | T-09 | E-REV-01 |
| T-11 | Back-test report | RPT-01, RPT-02 | T-06 | E-RPT-01 |
| T-12 | Offline bundle, network block, read-only check, guides | SEC-03, SEC-04, OPS-01, OPS-02 | T-10, T-11 | E-SEC-02, E-OPS-01 |
| T-13 | Officer review pack (people run the sessions) | EXP-05, REV-07 | T-10, T-11 | E-HUM-01, E-HUM-02 |

**If time runs short,** protect T-01 to T-07 and T-11, with a basic list screen. For the demo, a correct back-test matters more than a polished screen.

## R2: DBE pilot

| Task | Build | Requirements | Needs | Evals |
|---|---|---|---|---|
| T-20 | Compliance sign-off (people) | SEC-08 | T-12 | E-HUM-04 |
| T-21 | Read-only database connector; single sign-on; multi-factor | ING-01, SEC-01, SEC-03 | T-12 | E-SEC-01, E-SEC-02 |
| T-22 | Capacity limit and temporary hiding | REV-05, REV-06 | T-10 | E-REV-02 |
| T-23 | Audit log, encryption and log cleaning | SEC-05, SEC-06 | T-12 | E-SEC-03 |
| T-24 | Drift monitoring, model approval and rollback | MLO-03, MLO-04, MLO-05 | T-06, T-08 | E-MLO-02 |
| T-25 | Backup, job recovery and load tests | OPS-03, OPS-04, OPS-05 | T-12 | E-OPS-02 |
| T-26 | Adoption tracking and exports | RPT-03, RPT-04 | T-11, T-22 | E-RPT-02, E-HUM-05 |
| T-27 | Amharic templates | EXP-06 | T-07 | E-HUM-03 |

## R3: production and more lenders

| Task | Build | Requirements | Needs | Evals |
|---|---|---|---|---|
| T-30 | Lender separation | TEN-01 | R2 | E-TEN-01 |
| T-31 | Adapter kit and second lender | TEN-02 | T-30 | E-TEN-01 |
| T-32 | KoFinance SACCO adapter | TEN-03 | T-31 | E-TEN-01 |

Before giving SACCOs a trained model, repeat the back-test on SACCO loans. A model trained on DBE's long project loans should not be assumed to transfer.
