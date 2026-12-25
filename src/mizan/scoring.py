"""Score a portfolio on one day or many (RSK-01, RSK-05, EXP-01)."""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np
import pandas as pd

from mizan.asof import Portfolio
from mizan.dates import to_iso
from mizan.model import Model
from mizan.reasons import Reason, explain, explainable

OUTPUT_COLUMNS = ["loan_id", "as_of", "status", "score", "flagged", "evidence"]


@dataclass
class Scored:
    rows: pd.DataFrame  # OUTPUT_COLUMNS plus outstanding
    reasons: dict[str, list[Reason]]


def score_day(book: Portfolio, model: Model, day: int) -> Scored:
    f = book.facts(day)
    f = f[f.eligible.to_numpy()]
    known = f.enough_history.to_numpy()
    score = np.zeros(len(f))
    if known.any():
        score[known] = model.score(f[known])
    flagged = known & (score >= model.threshold)
    flagged[flagged] = explainable(f[flagged])
    hit = f[flagged]
    why = explain(hit, day, model.score, lambda loan: book.periods(day, loan))
    reasons = dict(zip(hit.loan_id, why, strict=True))
    rows = pd.DataFrame({
        "loan_id": f.loan_id.to_numpy(),
        "as_of": to_iso(day),
        "status": np.where(known, "scored", "insufficient_history"),
        "score": score,
        "flagged": flagged.astype(int),
        "evidence": [evidence_json(reasons.get(i, [])) for i in f.loan_id],
        "outstanding": f.outstanding.to_numpy(),
    })  # fmt: skip
    return Scored(rows, reasons)


def evidence_json(reasons: list[Reason]) -> str:
    seen = {e["metric"]: e for r in reasons for e in r.evidence}
    return json.dumps(list(seen.values()))


def score_range(book: Portfolio, model: Model, start: int, end: int) -> pd.DataFrame:
    parts = [score_day(book, model, t).rows[OUTPUT_COLUMNS] for t in range(start, end + 1, 7)]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=OUTPUT_COLUMNS)
