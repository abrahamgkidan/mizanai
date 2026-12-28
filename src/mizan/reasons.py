"""Fixed-template reasons (EXP-01 to EXP-04). No language model; every number comes from `Portfolio.facts`."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from mizan.dates import to_iso

MAX_REASONS = 3
WORTH_SAYING_DAYS = 3.0

# {placeholders} are filled with a number and its unit, such as "18 days".
TEMPLATES: dict[str, str] = {
    "LATE_RISING": "The last three instalments were paid {last3} late on average, up from {prev3}.",
    "LATE_RISING_OPEN": "Counting what is still owed, the last three instalments are {last3} late on average so far, "
    "up from {prev3}.",
    "LATE": "The last three instalments were paid {last3} late on average.",
    "LATE_OPEN": "Counting what is still owed, the last three instalments are {last3} late on average so far.",
    "SPLIT": "Of the last six instalments, {splits} arrived in part or in more than one payment.",
    "SPLIT_SHORT": "Of the instalments due so far, {splits} arrived in part or in more than one payment.",
    "OVERDUE": "The oldest instalment not yet paid in full is {dpd} past due.",
    "LONGEST": "The longest delay among the last six instalments was {longest}.",
    "LONGEST_OPEN": "The longest delay among the last six instalments is {longest} so far.",
    "LONGEST_SHORT": "The longest delay among the instalments due so far was {longest}.",
    "LONGEST_SHORT_OPEN": "The longest delay among the instalments due so far is {longest} and still running.",
}

# What a reason refers to.
PERIODS: dict[str, str] = {
    "PERIOD_ONE": "instalment due {start}",
    "PERIOD": "instalments due {start} to {end}",
    "AS_OF": "as of {day}",
}

# Phrases that claim a cause, accuse the borrower, or present an outcome as certain (EXP-04).
BANNED_PHRASES: tuple[str, ...] = (
    "because", "due to", "caused by", "as a result of", "owing to", "resulting from", "leads to",
    "refuses", "refused", "unwilling", "dishonest", "fraud", "deliberate", "negligent", "irresponsible", "hiding",
    "evading", "bad borrower", "cannot afford", "in financial trouble",
    "will default", "will fail", "will miss", "certain to", "is certain", "certainly", "definitely", "guaranteed",
    "inevitable", "is going to",
)  # fmt: skip


def check_sentence(text: str) -> None:
    low = text.lower()
    for phrase in BANNED_PHRASES:
        if phrase in low:
            raise ValueError(f"banned phrase {phrase!r} in: {text}")


for _t in TEMPLATES.values():
    check_sentence(_t)


@dataclass(frozen=True)
class Reason:
    code: str
    sentence: str
    period: str
    evidence: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "sentence": self.sentence, "period": self.period, "evidence": self.evidence}


# What each reason would look like had the loan behaved well. The fall in score is how much the reason matters.
_WELL: dict[str, dict[str, Any]] = {
    "LATE_RISING": {"avg_days_late_last3": "avg_days_late_prev3", "days_late_last1": "avg_days_late_prev3",
                    "days_late_last2": "avg_days_late_prev3", "lateness_change": 0.0},
    "LATE": {"avg_days_late_last3": 0.0, "days_late_last1": 0.0, "days_late_last2": 0.0, "lateness_change": 0.0,
             "share_late_last6": 0.0},
    "SPLIT": {"split_count_last6": 0},
    "OVERDUE": {"days_past_due": 0.0, "days_late_last1": 0.0},
    "LONGEST": {"max_days_late_last6": "avg_days_late_last3"},
}  # fmt: skip


def candidates(f: pd.DataFrame) -> pd.DataFrame:
    """Which reasons are true and worth saying, one boolean column each."""
    rising = (
        (f.instalments_due >= 4) & (f.avg_days_late_last3 >= WORTH_SAYING_DAYS)
        & (f.lateness_change >= WORTH_SAYING_DAYS)
    )  # fmt: skip
    return pd.DataFrame({
        "LATE_RISING": rising,
        "LATE": (f.avg_days_late_last3 >= WORTH_SAYING_DAYS) & ~rising,
        "SPLIT": (f.split_count_last6 >= 1) & ~f.split_unsettled,
        "OVERDUE": f.days_past_due >= 1,
        "LONGEST": f.max_days_late_last6 >= 7,
    })  # fmt: skip


def explainable(f: pd.DataFrame) -> np.ndarray:
    """A loan is only flagged when there is something an officer can check."""
    return candidates(f).to_numpy().any(axis=1)


def _days(v: float) -> str:
    n = round(v)
    return "1 day" if n == 1 else f"{n} days"


def _period(p: dict[str, tuple[int, int]], *parts: str) -> str:
    spans = [p[x] for x in parts if x in p]
    lo, hi = min(s[0] for s in spans), max(s[1] for s in spans)
    return PERIODS["PERIOD_ONE" if lo == hi else "PERIOD"].format(start=to_iso(lo), end=to_iso(hi))


def _write(kind: str, row: Any, periods: dict[str, tuple[int, int]], day: int) -> Reason:
    still_open = "_OPEN" if row.unpaid_last3 else ""
    code, metrics, period = kind, [], ""
    if kind in ("LATE_RISING", "LATE"):
        code = kind + still_open
        metrics = ["avg_days_late_last3"] + (["avg_days_late_prev3"] if kind == "LATE_RISING" else [])
        period = _period(periods, "last3", *(["prev3"] if kind == "LATE_RISING" else []))
    elif kind == "SPLIT":
        code = "SPLIT" if row.instalments_due >= 6 else "SPLIT_SHORT"
        metrics, period = ["split_count_last6"], _period(periods, "last6")
    elif kind == "OVERDUE":
        metrics, period = ["days_past_due"], PERIODS["AS_OF"].format(day=to_iso(day))
    else:
        running = row.days_past_due > 0 and row.days_past_due >= row.max_days_late_last6
        code = "LONGEST" + ("" if row.instalments_due >= 6 else "_SHORT") + ("_OPEN" if running else "")
        metrics, period = ["max_days_late_last6"], _period(periods, "last6")
    sentence = TEMPLATES[code].format(
        last3=_days(row.avg_days_late_last3), prev3=_days(row.avg_days_late_prev3), splits=int(row.split_count_last6),
        dpd=_days(row.days_past_due), longest=_days(row.max_days_late_last6),
    )  # fmt: skip
    check_sentence(sentence)
    evidence = [{"metric": m, "value": round(float(getattr(row, m)), 2)} for m in metrics]
    return Reason(code, sentence, period, evidence)


def explain(
    f: pd.DataFrame, day: int, score: Callable[[pd.DataFrame], np.ndarray],
    periods: Callable[[int], dict[str, tuple[int, int]]],
) -> list[list[Reason]]:  # fmt: skip
    """Up to three reasons per row of `f`, the one that moves the score most first."""
    if f.empty:
        return []
    said = candidates(f)
    base = score(f)
    weight = np.full(said.shape, -np.inf)
    for j, kind in enumerate(said.columns):
        on = said[kind].to_numpy()
        if on.any():
            g = f[on].copy()
            for col, well in _WELL[kind].items():
                g[col] = g[well].to_numpy() if isinstance(well, str) else well
            weight[on, j] = np.round(base[on] - score(g), 9)
    # ties keep the order of the columns above
    order = np.argsort(-weight, axis=1, kind="stable")
    out = []
    for i, row in enumerate(f.itertuples()):
        kinds = [said.columns[j] for j in order[i] if np.isfinite(weight[i, j])][:MAX_REASONS]
        p = periods(int(f.index[i]))
        out.append([_write(k, row, p, day) for k in kinds])
    return out
