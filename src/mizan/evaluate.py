"""Back-test measures (RPT-01, RPT-02), written from the definitions in SPEC section 5 and EVALS section 3."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from mizan.asof import Portfolio
from mizan.dates import NEVER, series_to_days

HORIZON = 180
QUIET_DAYS = 90
GRACE_AFTER_MISS = 29
ACTIONABLE_LEAD = 30


@dataclass
class Assessment:
    metrics: dict[str, float]
    counts: dict[str, dict[str, int]]
    alerts: pd.DataFrame  # loan, day, lead, correct
    problems: pd.DataFrame  # loan, missed_on, lead (NaN when not caught), watch_lead


def alerts(loan: np.ndarray, day: np.ndarray, missed: np.ndarray) -> pd.DataFrame:
    """First flag on a loan after a quiet spell, and whether trouble followed."""
    order = np.lexsort((day, loan))
    loan, day = loan[order], day[order]
    new = np.ones(len(loan), dtype=bool)
    if len(loan) > 1:
        new[1:] = (loan[1:] != loan[:-1]) | (day[1:] - day[:-1] > QUIET_DAYS)
    a = pd.DataFrame({"loan": loan[new], "day": day[new]})
    a["lead"] = missed[a.loan.to_numpy(dtype=np.int64)] - a.day
    a["correct"] = (a.lead >= -GRACE_AFTER_MISS) & (a.lead <= HORIZON)
    return a


def assess(book: Portfolio, pred: pd.DataFrame, start: int, end: int, data_end: int) -> Assessment:
    missed = book.first_missed(data_end)
    loan = pd.Index(book.ids).get_indexer(pd.Index(pred.loan_id))
    if (loan < 0).any():
        raise ValueError("the back-test names loans that are not in this data")
    day = series_to_days(pred.as_of) if pred.as_of.dtype.kind not in "iu" else pred.as_of.to_numpy()
    if len(day) and (day.min() < start or day.max() > end):
        raise ValueError("the back-test has dates outside the reported period")
    flagged = pred.flagged.to_numpy() == 1
    scored = (pred.status == "scored").to_numpy()
    a = alerts(loan[flagged], day[flagged], missed)

    # Problem loans that could have been flagged at least 30 days ahead
    since = np.full(book.n, NEVER, dtype=np.int64)
    np.minimum.at(since, loan[scored], day[scored])
    could = np.flatnonzero(
        (missed >= start + ACTIONABLE_LEAD) & (missed <= end) & (since <= missed - ACTIONABLE_LEAD)
    )  # fmt: skip
    useful = flagged & (day < missed[loan]) & (day >= missed[loan] - HORIZON)
    first = np.full(book.n, NEVER, dtype=np.int64)
    np.minimum.at(first, loan[useful], day[useful])
    after = book.w_day >= missed[book.w_loan]
    listed = np.full(book.n, NEVER, dtype=np.int64)
    np.minimum.at(listed, book.w_loan[after], book.w_day[after])

    p = pd.DataFrame({"loan": could, "missed_on": missed[could]})
    p["lead"] = np.where(first[could] < NEVER, missed[could] - first[could], np.nan)
    p["watch_lead"] = np.where((first[could] < NEVER) & (listed[could] < NEVER), listed[could] - first[could], np.nan)
    caught, early = int(p.lead.notna().sum()), int((p.lead >= ACTIONABLE_LEAD).sum())

    monthly = scored & ((day - start) % 28 == 0) & (missed[loan] > day)
    label = missed[loan[monthly]] <= day[monthly] + HORIZON
    ap = float(average_precision_score(label, pred.score.to_numpy()[monthly])) if label.any() else 0.0

    freq = book.loans.frequency_months.to_numpy()[could]
    ratio = lambda n, d: n / d if d else 0.0  # noqa: E731
    by_freq = lambda k: ratio(int(p.lead[freq == k].notna().sum()), int((freq == k).sum()))  # noqa: E731
    right = int(a.correct.sum())
    metrics = {
        "problem_loans": len(p),
        "alerts": len(a),
        "alerts_per_week": round(len(a) / ((end - start) / 7), 2) if end > start else float(len(a)),
        "precision": ratio(right, len(a)),
        "recall_before_miss": ratio(caught, len(p)),
        "recall_30d_before_miss": ratio(early, len(p)),
        "median_days_before_miss": float(p.lead.median()) if caught else 0.0,
        "median_days_before_watchlist": float(p.watch_lead.median()) if p.watch_lead.notna().any() else 0.0,
        "average_precision": ap,
        "recall_monthly": by_freq(1),
        "recall_quarterly": by_freq(3),
    }
    counts = {
        "precision": {"numerator": right, "denominator": len(a)},
        "recall_before_miss": {"numerator": caught, "denominator": len(p)},
        "recall_30d_before_miss": {"numerator": early, "denominator": len(p)},
        "median_days_before_miss": {"numerator": caught, "denominator": len(p)},
        "median_days_before_watchlist": {"numerator": int(p.watch_lead.notna().sum()), "denominator": len(p)},
    }
    return Assessment(metrics, counts, a, p)
