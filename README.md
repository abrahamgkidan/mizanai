# MizanAI build kit

| File | Use |
|---|---|
| `SPEC.md` | What to build |
| `EVALS.md` | How we know it works |
| `TASKS.md` | Order of work |
| `AGENTS.md` | Rules for coding agents |
| `evals/` | Runnable evals, synthetic data and reference model |
| `check_kit.py` | Confirms every requirement has a task and an eval |

## Start

1. Put this folder in a new private repository and protect `main` and `evals/`.
2. Run `python check_kit.py`, then the reference example in `EVALS.md`.
3. Give your orchestrating agent the prompt below.

> Read AGENTS.md, SPEC.md, EVALS.md and TASKS.md. Act as the orchestrator. Deliver release R1 only, starting with T-01. Follow the task loop, run independent tasks in parallel, and never edit protected files. Open one pull request per task with its eval output. Stop at every human gate and list what you need from me.
