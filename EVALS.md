# MizanAI evals

These evals decide whether the work is finished. `evals/evals.yaml` is the full list; this page explains it.

## 1. Three kinds

| Kind | What it is | Who runs it |
|---|---|---|
| Runnable | Supplied here and already working | CI, on every pull request that touches import, scoring or reasons |
| Test | Pass condition supplied; agents write the test | CI, on every pull request |
| Human | A named person's judgement | People, before each release |

An eval that has not been run counts as failed.

## 2. Run them

```
pip install numpy pandas scikit-learn pyyaml
cd evals
python run_evals.py \
  --train    "mizan train --data {data} --cutoff {cutoff} --model {model}" \
  --backtest "mizan backtest --data {data} --from {start} --to {end} --model {model} --out {out}" \
  --validate "mizan validate --data {data} --report {out}" \
  --seeds 1 2 3 4 5 --report report.json
```

To see a passing run before any product code exists, use the supplied reference model:

```
python run_evals.py \
  --train    "python reference.py train --mode gbm --data {data} --cutoff {cutoff} --model {model}" \
  --backtest "python reference.py backtest --data {data} --from {start} --to {end} --model {model} --out {out}" \
  --validate "python reference.py validate --data {data} --out {out}" --seeds 1 2 3 4 5
```

Each seed creates 3,000 synthetic loans. The system trains on what was recorded by 31 December 2023, then scores each week to 31 March 2025. Outcomes are read to 31 December 2025.

## 3. Runnable gates

| Eval | Question | Gate |
|---|---|---|
| E-DATA-01 | Are all planted data defects found and counted? | No wrong counts |
| E-LEAK-01 | Do scores change when future records are removed? | 0 rows change |
| E-COV-01 | Does every eligible loan get a row? | 100% |
| E-EXP-01 | Do the numbers in the reasons match the records? | 100% |
| E-MOD-01 | Are alerts useful, early and better than simple rules? | See below |

| E-MOD-01 measure | Meaning | Gate (average across seeds) |
|---|---|---|
| precision | Correct alerts ÷ all alerts | ≥ 0.60 |
| recall_before_miss | Problem loans flagged before the first missed payment ÷ all that could have been | ≥ 0.45 |
| recall_30d_before_miss | Same, flagged at least 30 days before | ≥ 0.35 |
| median_days_before_miss | Typical lead time, for loans caught | ≥ 30 days |
| ap_lift_over_rules | Ranking quality (average precision) above the rules baseline | ≥ 0.10 |

Read lead time together with recall: it covers only the loans that were caught.

**Results from the supplied systems (seeds 1 to 5, 25 December 2026):**

| Measure | Simple rules | Reference model |
|---|---|---|
| precision | 0.57 | 0.61 |
| recall_before_miss | 0.46 | 0.54 |
| recall_30d_before_miss | 0.33 | 0.45 |
| median_days_before_miss | 53 | 75 |
| ap_lift_over_rules | 0 | 0.18 |
| All gates | Fail, as intended | Pass |

Two deliberately broken versions were also run on seed 1. One read future payments and failed E-LEAK-01. The other changed quoted numbers and dropped loans, and failed E-EXP-01 and E-COV-01.

**What a pass means.** The pipeline works and does not cheat. It does not show that MizanAI predicts trouble at DBE, because we wrote the patterns in the synthetic data. Never quote synthetic results as product accuracy.

## 4. DBE back-test

Run inside DBE's environment, by people, on data the model has never seen.

1. Agree definitions D1, D2 and D3 and the test period **before** looking at results.
2. Count problem loans in the test period. Under 50, report the rules score only.
3. Run once on the test period. Any later tuning needs a new, untouched period.
4. Report DBE's three measures with 95% confidence intervals, for all loans and by repayment frequency, sector and size. Resample by borrower.
5. List every missed problem loan and the likely reason.

| Measure | Starting target | Minimum to begin the pilot |
|---|---|---|
| Correct alerts | 70% | Better than DBE's rules baseline at the same number of alerts |
| Problem loans caught before the miss | 50% | Better than the baseline |
| Median lead before the first missed payment | 15 days, which is about 45 before the watch list | More than 0 |

The 70% and 50% come from the KAMA application. The reference model did not reach both together even on synthetic data, so present them as goals to test, not commitments. DBE signs the final targets (E-HUM-05).

## 5. Officer review

- **Blind review (E-HUM-01):** 30 past loans: 10 correct flags, 10 false alarms, 5 missed and 5 healthy, in random order with outcomes hidden. For each: *Would you act? Is the reason actionable, unclear or wrong?*
- **Usability (E-HUM-02):** two or three officers complete a real weekly list without help. Record time, errors and questions.

## 6. Pilot measures

Review every two weeks. Go/no-go at sprint 3; final decision at sprint 6.

| Measure | Stop and investigate if |
|---|---|
| Flags reviewed within 7 days | Below 70% |
| Flags leading to an action | Below 25% |
| "Reason is wrong" reports | Any |
| Weekly run completed on time | One missed week |
| Scores changed by late-recorded data | Over 5% of loans |

A three-month pilot is shorter than the 180-day outcome window. It can prove use, reliability and early results. The historical back-test remains the main accuracy evidence.

## 7. Keep the evals honest

- Agents cannot change `evals/`. A person approves any change, with the reason recorded.
- CI also runs three secret seeds. Agents see pass or fail, not the seeds.
- Break the system on purpose once per release: use a future payment, change a quoted number, drop a loan. Each must fail its gate.
- Report every gate, including failures. Never average a safety gate.
