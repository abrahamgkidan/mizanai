# MizanAI

Early warning of repayment trouble, for lenders. Each week MizanAI reads repayment records, scores every active loan,
and gives credit officers a short ranked list with reasons they can check. Officers decide what to do.

**Status:** release R1 (KAMA demo) is built and tested on synthetic data only. It has never seen a real loan, so no
figure here says anything about accuracy at a bank.

| To | Read |
|---|---|
| Install it on a server | [docs/guides/INSTALL.md](docs/guides/INSTALL.md) |
| Run it each week | [docs/guides/OPERATE.md](docs/guides/OPERATE.md) |
| Back up, or handle an incident | [BACKUP.md](docs/guides/BACKUP.md), [INCIDENTS.md](docs/guides/INCIDENTS.md) |
| Run the officer review sessions | [docs/officer-review.md](docs/officer-review.md) |
| See commands and the web API | [docs/contract.md](docs/contract.md) |
| See what is proven, and what is not | [docs/r1-status.md](docs/r1-status.md) |

## Work on it

You need Python 3.12 or later, Node 22 and Docker.

```
python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
(cd web && npm ci && npm run build)
docker run -d --name mizan-pg -e POSTGRES_PASSWORD=dev -p 127.0.0.1:5433:5432 postgres:16-alpine
export MIZAN_TEST_DATABASE_URL=postgresql+pg8000://postgres:dev@127.0.0.1:5433/postgres
pytest -n 4 --dist loadfile
```

| Code | Does |
|---|---|
| `src/mizan/ingest.py` | Reads the lender's files, names defects, sets bad rows aside |
| `src/mizan/asof.py` | Works out what was knowable about each loan on a day |
| `src/mizan/model.py`, `scoring.py`, `reasons.py` | Rules score, trained model, flags, sentences |
| `src/mizan/evaluate.py`, `report.py` | Back-test measures and report |
| `src/mizan/db.py`, `jobs.py`, `review.py`, `security.py`, `api.py` | Database, weekly runs, review, sign-in, web API |
| `web/` | Review screens |
| `deploy/`, `scripts/` | Offline bundle and checks |

`tests/spec` was written from the specification by someone who had not seen the code. `tests/unit` is the builder's.

## Build kit

| File | Use |
|---|---|
| `SPEC.md` | What to build |
| `EVALS.md` | How we know it works |
| `TASKS.md` | Order of work |
| `AGENTS.md` | Rules for coding agents |
| `evals/` | Runnable evals, synthetic data and reference model |
| `check_kit.py` | Confirms every requirement has a task and an eval |

### Start

1. Put this folder in a new private repository and protect `main` and `evals/`.
2. Run `python check_kit.py`, then the reference example in `EVALS.md`.
3. Give your orchestrating agent the prompt below.

> Read AGENTS.md, SPEC.md, EVALS.md and TASKS.md. Act as the orchestrator. Deliver release R1 only, starting with T-01. Follow the task loop, run independent tasks in parallel, and never edit protected files. Open one pull request per task with its eval output. Stop at every human gate and list what you need from me.
