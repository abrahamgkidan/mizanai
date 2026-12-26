"""Back-test report (RPT-01, RPT-02): DBE's three measures, the counts behind them, and the rules beside the model."""

from __future__ import annotations

import html
from typing import Any

import numpy as np
import pandas as pd

from mizan.asof import Portfolio
from mizan.dates import to_day, to_iso
from mizan.evaluate import HORIZON, Assessment, alerts, assess
from mizan.model import Model
from mizan.scoring import score_range

RESAMPLES = 1000
SMALL_SAMPLE = 50


def _clean(x: Any) -> Any:
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else x


def _intervals(book: Portfolio, a: Assessment, keep: np.ndarray | None = None) -> dict[str, list[float | None]]:
    """95% intervals from resampling borrowers, because one borrower's loans are not independent."""
    who = pd.factorize(book.loans.borrower_id)[0]
    al, pr = a.alerts, a.problems
    if keep is not None:
        al, pr = al[keep[al.loan]], pr[keep[pr.loan]]
    g, n = np.random.default_rng(0), int(who.max()) + 1
    right = np.bincount(who[al.loan], al.correct.astype(float), n)
    total = np.bincount(who[al.loan], minlength=n)
    caught = np.bincount(who[pr.loan], pr.lead.notna().astype(float), n)
    problems = np.bincount(who[pr.loan], minlength=n)
    leads, lead_who = pr.lead.to_numpy(), who[pr.loan]
    order = np.argsort(leads)
    leads, lead_who = leads[order], lead_who[order]
    leads, lead_who = leads[np.isfinite(leads)], lead_who[np.isfinite(leads)]
    out: dict[str, list[float]] = {"precision": [], "recall_before_miss": [], "median_days_before_miss": []}
    for _ in range(RESAMPLES):
        w = np.bincount(g.integers(0, n, n), minlength=n)
        if (d := w @ total) > 0:
            out["precision"].append(float(w @ right / d))
        if (d := w @ problems) > 0:
            out["recall_before_miss"].append(float(w @ caught / d))
        cum = np.cumsum(w[lead_who])
        if len(cum) and cum[-1] > 0:
            out["median_days_before_miss"].append(float(leads[np.searchsorted(cum, cum[-1] / 2)]))
    return {k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] if v else [None, None]
            for k, v in out.items()}  # fmt: skip


def _group(book: Portfolio, a: Assessment, keep: np.ndarray) -> dict[str, Any]:
    al, pr = a.alerts[keep[a.alerts.loan]], a.problems[keep[a.problems.loan]]
    caught, right = int(pr.lead.notna().sum()), int(al.correct.sum())
    return {
        "alerts": len(al), "correct": right, "unneeded": len(al) - right,
        "precision": right / len(al) if len(al) else None,
        "problem_loans": len(pr), "caught": caught, "missed": len(pr) - caught,
        "recall_before_miss": caught / len(pr) if len(pr) else None,
        "median_days_before_miss": _clean(float(pr.lead.median())) if caught else None,
        "ci95": _intervals(book, a, keep),
    }  # fmt: skip


def _segments(book: Portfolio, a: Assessment) -> dict[str, list[dict[str, Any]]]:
    freq = book.loans.frequency_months.map(lambda m: {1: "monthly", 3: "quarterly"}.get(m, f"every {m} months"))
    cuts = np.quantile(book.loans.principal, [1 / 3, 2 / 3]) if book.n else [0, 0]
    size = pd.Series(np.array(["smaller", "middle", "larger"])[np.searchsorted(cuts, book.loans.principal)])
    out = {}
    for name, col in (("frequency", freq), ("sector", book.loans.sector), ("size", size)):
        out[name] = [{"group": str(v), **_group(book, a, (col == v).to_numpy())} for v in sorted(col.unique())]
    return out


def _side(book: Portfolio, a: Assessment, threshold: float | None) -> dict[str, Any]:
    c = a.counts["precision"]
    return {
        "metrics": {k: _clean(v) for k, v in a.metrics.items()},
        "counts": a.counts,
        "correct_flags": c["numerator"],
        "unneeded_flags": c["denominator"] - c["numerator"],
        "missed_problem_loans": len(a.problems) - a.counts["recall_before_miss"]["numerator"],
        "ci95": _intervals(book, a),
        "threshold": threshold,
    }


def _same_effort(book: Portfolio, rules: pd.DataFrame, wanted: int, missed: np.ndarray) -> float:
    """The rules threshold that raises about as many alerts as the model did."""
    # The back-test already holds every score, so only the cut moves. Flags still need a checkable reason.
    ok = rules[(rules.status == "scored") & rules.explainable]
    loan = pd.Index(book.ids).get_indexer(pd.Index(ok.loan_id))
    day, score = ok.as_of.map(to_day).to_numpy(), ok.score.to_numpy()
    cuts = np.unique(np.quantile(score, np.linspace(0.8, 1, 200))) if len(score) else np.array([1.0])
    gap = [abs(len(alerts(loan[score >= c], day[score >= c], missed)) - wanted) for c in cuts]
    return float(cuts[int(np.argmin(gap))])


def _why_missed(book: Portfolio, pred: pd.DataFrame, loan: int, missed_on: int, threshold: float | None) -> str:
    p = pred[pred.loan_id == book.ids[loan]]
    day = p.as_of.map(to_day)
    window = p[(day >= missed_on - HORIZON) & (day < missed_on)]
    if window.empty or not (window.status == "scored").any():
        return "Not scored in the 180 days before the miss."
    f = book.facts(missed_on - 1).iloc[loan]
    if f.max_days_late_last6 < 3 and f.split_count_last6 == 0:
        return "Repayments were on time until the miss, so the records gave no warning."
    top = f"{window.score.max():.2f}"
    limit = f" of {threshold:.2f}" if threshold is not None else ""
    return f"Some late or part payments, but the highest score ({top}) stayed below the flag threshold{limit}."


def build(
    book: Portfolio, pred: pd.DataFrame, start: str, end: str, data_end: str, threshold: float | None = None,
    model_kind: str = "", data_note: str = "", training_cutoff: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    s, e, last = to_day(start), to_day(end), to_day(data_end)
    if last < e + HORIZON + 90:
        note_short = f"Outcomes are complete only for flags raised by {to_iso(last - HORIZON - 90)}."
    else:
        note_short = ""
    missed = book.first_missed(last)
    a = assess(book, pred, s, e, last)
    default = Model("rules", 0.42)
    rules = score_range(book, default, s, e)
    rules["explainable"] = _explainable(book, rules)
    r = assess(book, rules, s, e, last)
    cut = _same_effort(book, rules, len(a.alerts), missed)
    same = rules.assign(flagged=((rules.status == "scored") & rules.explainable & (rules.score >= cut)).astype(int))
    q = assess(book, same, s, e, last)

    not_caught = a.problems[a.problems.lead.isna()]
    missed_list = [
        {"loan_id": str(book.ids[i]), "first_missed_payment": to_iso(d), "sector": book.loans.sector[i],
         "frequency_months": int(book.loans.frequency_months[i]),
         "likely_reason": _why_missed(book, pred, i, d, threshold)}
        for i, d in zip(not_caught.loan, not_caught.missed_on, strict=True)
    ]  # fmt: skip
    n = len(a.problems)
    notes = [
        "The score ranks loans. It is not a probability of default.",
        "Lead time covers only the loans that were caught; read it beside the share caught.",
    ]
    if n < SMALL_SAMPLE:
        notes.insert(0, f"Only {n} problem loans fall in this period, fewer than {SMALL_SAMPLE}. "
                        "Report the rules score only and make no claim about model accuracy.")  # fmt: skip
    if training_cutoff and start <= training_cutoff:
        notes.insert(0, f"NOT A FAIR TEST: the model learned from records up to {training_cutoff}, which overlaps this "
                        "period. Its figures here are better than it would achieve on new loans.")  # fmt: skip
    notes += [x for x in (note_short, data_note) if x]
    return {
        "period": {"from": start, "to": end, "outcomes_to": data_end},
        "model_kind": model_kind,
        "model": _side(book, a, threshold),
        "rules": _side(book, r, default.threshold),
        "rules_same_alerts": _side(book, q, cut),
        "segments": _segments(book, a),
        "missed_problem_loans": missed_list,
        "notes": notes,
    }


def _explainable(book: Portfolio, pred: pd.DataFrame) -> np.ndarray:
    from mizan.reasons import explainable

    out = np.zeros(len(pred), dtype=bool)
    for day, rows in pred.groupby("as_of").indices.items():
        f = book.facts(to_day(str(day)))
        ok = pd.Series(explainable(f), index=f.loan_id)
        out[rows] = ok.reindex(pred.loan_id.to_numpy()[rows]).to_numpy()
    return out


# ---------- printable page ----------

_CSS = """body{font:15px/1.5 system-ui,sans-serif;color:#1c2430;max-width:960px;margin:32px auto;padding:0 20px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 8px}table{border-collapse:collapse;width:100%}
th,td{padding:7px 10px;border-bottom:1px solid #dde2e8;text-align:left;vertical-align:top}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}small{color:#5b6675}li{margin:4px 0}"""


def _pct(v: float | None, c: dict[str, int] | None = None, ci: list[float | None] | None = None) -> str:
    if v is None:
        return "no cases"
    text = f"{v:.0%}"
    if c:
        text += f"<br><small>{c['numerator']} of {c['denominator']}</small>"
    if ci and ci[0] is not None and ci[1] is not None:
        text += f"<br><small>95% interval {ci[0]:.0%} to {ci[1]:.0%}</small>"
    return text


def _table(head: list[str], rows: list[list[str]]) -> str:
    cell = lambda tag, i, v: f"<{tag}{' class=n' if i else ''}>{v}</{tag}>"  # noqa: E731
    body = "".join("<tr>" + "".join(cell("td", i, v) for i, v in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><tr>{''.join(cell('th', i, h) for i, h in enumerate(head))}</tr>{body}</table>"


def to_html(r: dict[str, Any]) -> str:
    sides = [r["model"], r["rules_same_alerts"], r["rules"]]

    def days(s: dict[str, Any], k: str) -> str:
        c = s["counts"][k]
        if not c["numerator"]:
            return "none caught"
        ci = s["ci95"].get(k)
        extra = f"<br><small>95% interval {ci[0]:.0f} to {ci[1]:.0f}</small>" if ci and ci[0] is not None else ""
        return f"{s['metrics'][k]:.0f} days<br><small>{c['numerator']} loans</small>{extra}"

    def lead(k: str) -> list[str]:
        return [days(s, k) for s in sides]

    def share(k: str) -> list[str]:
        return [_pct(s["metrics"][k], s["counts"][k], s["ci95"].get(k)) for s in sides]

    main = _table(
        ["Measure", "MizanAI", "Simple rules, same number of flags", "Simple rules, standard setting"],
        [
            ["Days flagged before the first missed payment (median)", *lead("median_days_before_miss")],
            ["Days ahead of the bank's watch list (median)", *lead("median_days_before_watchlist")],
            ["Correct flags", *share("precision")],
            ["Unneeded flags", *(str(s["unneeded_flags"]) for s in sides)],
            ["Problem loans flagged before the miss", *share("recall_before_miss")],
            ["Flagged at least 30 days before", *share("recall_30d_before_miss")],
            ["Problem loans missed", *(str(s["missed_problem_loans"]) for s in sides)],
        ],
    )
    seg = ""
    for name, groups in r["segments"].items():
        rows = [
            [html.escape(g["group"]),
             _pct(g["precision"], {"numerator": g["correct"], "denominator": g["alerts"]}, g["ci95"]["precision"]),
             _pct(g["recall_before_miss"], {"numerator": g["caught"], "denominator": g["problem_loans"]},
                  g["ci95"]["recall_before_miss"]),
             "none caught" if g["median_days_before_miss"] is None else f"{g['median_days_before_miss']:.0f}"]
            for g in groups
        ]  # fmt: skip
        seg += f"<h2>By {name}</h2>" + _table(["Group", "Correct flags", "Caught before the miss", "Median days"], rows)
    lost = _table(
        ["Loan", "First missed payment", "Sector", "Likely reason"],
        [[html.escape(str(m[k])) for k in ("loan_id", "first_missed_payment", "sector", "likely_reason")]
         for m in r["missed_problem_loans"]],
    ).replace(" class=n", "")  # fmt: skip
    p = r["period"]
    notes = "".join(f"<li>{html.escape(n)}</li>" for n in r["notes"])
    return (
        f"<!doctype html><html lang=en><meta charset=utf-8><title>MizanAI back-test</title><style>{_CSS}</style>"
        f"<h1>MizanAI back-test</h1><p>Weekly scores from {p['from']} to {p['to']}; outcomes read to "
        f"{p['outcomes_to']}.</p><ul>{notes}</ul>{main}{seg}"
        f"<h2>Problem loans that were missed ({len(r['missed_problem_loans'])})</h2>{lost}</html>"
    )


def is_full(r: dict[str, Any]) -> bool:
    """Has it everything the approval page and the monitoring rely on?"""
    try:
        sides = [r[k] for k in ("model", "rules", "rules_same_alerts")]
        needed = [r["period"][k] for k in ("from", "to", "outcomes_to")] + [
            s[k] for s in sides for k in ("counts", "ci95")
        ]
        figures = [r["model"]["metrics"][k] for k in ("precision", "recall_before_miss")]
        lists = [r["notes"], r["missed_problem_loans"], *r["segments"].values()]
    except (KeyError, TypeError, AttributeError):
        return False
    return (
        None not in needed
        and all(isinstance(x, int | float) for x in figures)
        and all(isinstance(x, list) for x in lists)
    )
