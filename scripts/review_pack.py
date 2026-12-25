"""Make the blind officer review pack (T-13, EVALS section 5): 30 past loans with outcomes hidden.

  python scripts/review_pack.py --data DIR --backtest FILE --model DIR --data-end DATE --out DIR

Writes sheet.html for officers and answers.csv for the person who runs the session. Never show officers the answers.
Shows ten correct flags, ten false alarms, five missed problem loans and five healthy loans, in random order.
"""

from __future__ import annotations

import argparse
import csv
import html
from pathlib import Path

import numpy as np
import pandas as pd

from mizan.asof import Portfolio
from mizan.dates import NEVER, to_day, to_iso
from mizan.evaluate import alerts
from mizan.ingest import Mapping, read_batch
from mizan.model import load_model
from mizan.reasons import explain

WANTED = {"correct flag": 10, "false alarm": 10, "missed": 5, "healthy": 5}
CSS = """body{font:15px/1.5 system-ui,sans-serif;max-width:820px;margin:24px auto;padding:0 16px;color:#15211f}
article{break-after:page;padding:20px 0;border-bottom:1px solid #aaa}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:4px 10px 4px 0;border-bottom:1px solid #ddd}.ask{margin:12px 0}"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("--data", "--backtest", "--model", "--data-end", "--out"):
        p.add_argument(name, required=True)
    p.add_argument("--mapping")
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()

    book = Portfolio(read_batch(a.data, Mapping.load(a.mapping)).require_accepted().tables)
    pred = pd.read_csv(a.backtest, dtype={"loan_id": str})
    end = to_day(a.data_end)
    missed = book.first_missed(end)
    day = pred.as_of.map(to_day).to_numpy()
    loan = pd.Index(book.ids).get_indexer(pd.Index(pred.loan_id))
    flagged = (pred.flagged == 1).to_numpy()
    scored = (pred.status == "scored").to_numpy()
    found = alerts(loan[flagged], day[flagged], missed)
    known = found[found.day + 270 <= end]  # the outcome window, and 90 days for trouble to show, must have passed
    never_flagged = np.setdiff1d(np.unique(loan[scored]), np.unique(loan[flagged]))
    start, stop = int(day.min()), int(day.max())

    g = np.random.default_rng(a.seed)
    pools: dict[str, list[tuple[int, int]]] = {
        "correct flag": [(int(r.loan), int(r.day)) for r in known[known.correct].itertuples()],
        "false alarm": [(int(r.loan), int(r.day)) for r in known[~known.correct].itertuples()],
        "missed": [(int(i), int(missed[i]) - 1) for i in never_flagged if start < missed[i] <= stop],
        "healthy": [(int(i), int(g.choice(day[(loan == i) & scored]))) for i in never_flagged if missed[i] == NEVER],
    }
    cases = []
    for kind, n in WANTED.items():
        pool = pools[kind]
        if len(pool) < n:
            print(f"only {len(pool)} of {n} cases available: {kind}")
        cases += [(kind, *pool[i]) for i in g.permutation(len(pool))[:n]]
    cases = [cases[i] for i in g.permutation(len(cases))]

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    model = load_model(a.model)  # so officers judge the reasons the product would show
    pages = []
    with open(out / "answers.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["case", "loan_id", "as_of", "kind", "first_missed_payment"])
        for n, (kind, i, t) in enumerate(cases, 1):
            w.writerow([n, book.ids[i], to_iso(t), kind, "" if missed[i] == NEVER else to_iso(missed[i])])
            facts = book.facts(t).iloc[[i]]
            # Written the same way for every case, so the wording does not give away which loans were flagged.
            why = explain(facts, t, model.score, lambda x, t=t: book.periods(t, x))[0]
            pages.append(page(book, n, i, t, [r.sentence for r in why]))
    body = "".join(pages)
    (out / "sheet.html").write_text(
        f"<!doctype html><html lang=en><meta charset=utf-8><title>Officer review</title><style>{CSS}</style>"
        "<h1>Officer review</h1><p>Judge each loan as if today were the date shown. Work alone. Write your start and "
        f"end time for each case.</p>{body}</html>",
        encoding="utf-8",
    )
    print(f"{len(cases)} cases written to {out}")


def page(book: Portfolio, n: int, i: int, t: int, reasons: list[str]) -> str:
    x, pos = book.loans.iloc[i], book.position(t)
    rows = [k for k in np.flatnonzero(book.loan == i) if book.due[k] <= t][-12:]
    lines = "".join(
        f"<tr><td>{to_iso(book.due[k])}<td>{book.owed[k]:,.0f}<td>{pos.amount[k]:,.0f}"
        f"<td>{to_iso(pos.paid[k]) if pos.paid[k] < NEVER else 'not yet'}</tr>"
        for k in rows
    )
    said = (
        "".join(f"<li>{html.escape(s)}</li>" for s in reasons) or "<li>Nothing notable in the repayment records.</li>"
    )
    return (
        f"<article><h2>Case {n}: records as of {to_iso(t)}</h2><p>{html.escape(x.sector.replace('_', ' '))}, "
        f"{html.escape(x['product'])}, principal {x.principal:,.0f} {html.escape(x.currency)}</p><ul>{said}</ul>"
        f"<table><tr><th>Due<th>Amount due<th>Paid so far<th>Paid in full</tr>{lines}</table>"
        "<p class=ask>Would you act? &#9744; Yes &#9744; No</p><p class=ask>The reason is &#9744; actionable "
        "&#9744; unclear &#9744; wrong</p><p class=ask>Start ________ End ________</p></article>"
    )


if __name__ == "__main__":
    main()
