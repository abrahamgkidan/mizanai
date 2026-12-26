"""Is the model still seeing what it learned from, and are its flags still right (MLO-03)?"""

from __future__ import annotations

import datetime as dt
import json
import math
from typing import Any

import numpy as np
import pandas as pd
import sqlalchemy as sa

from mizan import db
from mizan.asof import PROBLEM_DAYS, Portfolio
from mizan.dates import to_day, to_iso
from mizan.evaluate import HORIZON, assess

# Left out: inputs that grow only because loans get older. In a healthy book of 3,000 loans the rest stay below 0.04,
# in one of 300 loans below 0.21.
NUMBERS = (
    "avg_days_late_last3", "avg_days_late_prev3", "lateness_change", "max_days_late_last6", "split_count_last6",
    "days_past_due", "avg_days_late_all", "share_late_last6",
)  # fmt: skip
GROUPS = ("sector", "product", "frequency_months")
LIMIT = 0.25  # the usual reading of this index: 0.25 or more is a large change
MIN_LOANS = 120  # books with about 100 scored loans moved past the limit by chance in up to a third of weeks
FLAG_RATIO, FLAG_GAP = 3, 10
BEHIND_DAYS, BEHIND_INSTALMENTS, LIST_DAYS = 7, 5, 10
MATURE_DAYS, WINDOW_DAYS = HORIZON + PROBLEM_DAYS, 365
MIN_CASES = 20
GAP_DAYS = 14  # a longer break between this model's lists starts a new stretch
MISSING_SHARE = 0.05
Z99 = 2.576


# ---------- what the model saw ----------


def _bands(values: np.ndarray) -> dict[str, Any]:
    edges = np.unique(np.quantile(values, np.arange(1, 10) / 10))
    return {"edges": edges.tolist(), "counts": _in_bands(values, edges).tolist()}


def _in_bands(values: np.ndarray, edges: Any) -> np.ndarray:
    return np.bincount(np.searchsorted(edges, values), minlength=len(edges) + 1)


def reference(f: pd.DataFrame, score: np.ndarray, flagged: np.ndarray) -> dict[str, Any]:
    """How inputs and scores were spread in the validation period. Totals only, no loan can be told from it."""
    return {
        "loans": int(f.loan_id.nunique()),
        "numbers": {c: _bands(f[c].to_numpy(dtype=float)) for c in NUMBERS},
        "groups": {c: {str(k): int(n) for k, n in f[c].value_counts().sort_index().items()} for c in GROUPS},
        "score": _bands(score),
        "flagged_share": float(flagged.mean()),
    }


def shift(before: np.ndarray, now: np.ndarray) -> float:
    """Population stability index. Half a case is added to each band, so that an empty one can be compared."""
    p, q = ((n + 0.5) / (n.sum() + 0.5 * len(n)) for n in (before, now))
    return round(float(((q - p) * np.log(q / p)).sum()), 4)


def _band_shift(ref: dict[str, Any], values: np.ndarray) -> float:
    return shift(np.array(ref["counts"]), _in_bands(values, ref["edges"]))


def _group_shift(ref: dict[str, int], values: pd.Series) -> float:
    now = values.astype(str).value_counts()
    names = sorted(set(ref) | set(now.index))
    return shift(np.array([ref.get(k, 0) for k in names]), np.array([now.get(k, 0) for k in names]))


# ---------- the checks ----------

Alerts = list[dict[str, str]]


def _drift(ref: dict[str, Any] | None, f: pd.DataFrame, alerts: Alerts) -> tuple[dict[str, Any], dict[str, Any]]:
    n, flagged = len(f), int(f.flagged.sum())
    inputs: dict[str, Any] = {"status": "not_measured", "loans": n, "limit": LIMIT, "items": [], "note": None}
    scores: dict[str, Any] = {"status": "not_measured", "loans": n, "limit": LIMIT, "shift": None, "flagged": flagged,
                              "expected_flagged": None, "note": None}  # fmt: skip
    if ref is None or min(n, ref["loans"]) < MIN_LOANS:
        inputs["note"] = scores["note"] = (
            "This model was trained before monitoring existed. Train and approve a new one." if ref is None
            else f"{n} loans were scored and the model was validated on {ref['loans']}; {MIN_LOANS} of each are needed."
        )  # fmt: skip
        return inputs, scores

    moved = {c: _band_shift(ref["numbers"][c], f[c].to_numpy(dtype=float)) for c in NUMBERS}
    moved |= {c: _group_shift(ref["groups"][c], f[c]) for c in GROUPS}
    state = lambda v: "alert" if v >= LIMIT else "ok"  # noqa: E731
    inputs["items"] = [{"name": k, "shift": v, "status": state(v)} for k, v in moved.items()]
    inputs["status"] = state(max(moved.values()))
    for k, v in moved.items():
        if v >= LIMIT:
            text = f"{k} has moved away from what the model learned from (shift {v:.2f}, limit {LIMIT})."
            alerts.append({"check": "inputs", "message": text})

    by = _band_shift(ref["score"], f.score.to_numpy(dtype=float))
    expected = ref["flagged_share"] * n
    odd = abs(flagged - expected) >= FLAG_GAP and (flagged > FLAG_RATIO * expected or flagged * FLAG_RATIO < expected)
    scores |= {"shift": by, "expected_flagged": round(expected, 1), "status": "alert" if odd else state(by)}
    if by >= LIMIT:
        text = f"Scores have moved away from those in validation (shift {by:.2f}, limit {LIMIT})."
        alerts.append({"check": "scores", "message": text})
    if odd:
        text = f"{flagged} loans are flagged, where the validation period leads to about {expected:.0f}."
        alerts.append({"check": "scores", "message": text})
    return inputs, scores


def _records(book: Portfolio, day: int, alerts: Alerts) -> dict[str, Any]:
    known = book.p_recorded[book.p_recorded <= day]
    last = int(known.max()) if len(known) else None
    due = int(((book.due <= day) & (book.due > (last if last is not None else -1))).sum())
    behind = day - last if last is not None else None
    late = (behind is None or behind > BEHIND_DAYS) and due >= BEHIND_INSTALMENTS
    if late:
        newest = to_iso(last) if last is not None else "missing"
        text = f"The newest payment record is {newest}, and {due} instalments fell due since. Import a newer export."
        alerts.append({"check": "freshness", "message": text})
    return {"status": "alert" if late else "ok", "last_record": to_iso(last) if last is not None else None,
            "days_behind": behind, "list_age_days": None, "note": None}  # fmt: skip


def _best_case(hits: int, cases: int) -> float:
    """Upper end of the 99% Wilson interval."""
    p, z = hits / cases, Z99
    mid, half = p + z * z / (2 * cases), z * math.sqrt(p * (1 - p) / cases + z * z / (4 * cases * cases))
    return (mid + half) / (1 + z * z / cases)


def _accuracy(book: Portfolio, past: pd.DataFrame, day: int, claimed: dict[str, Any], alerts: Alerts) -> dict[str, Any]:
    out: dict[str, Any] = {"status": "not_measured", "from": None, "to": None, "flags": 0, "correct_flags": 0,
                           "expected_precision": claimed.get("precision"), "problem_loans": 0, "caught": 0,
                           "expected_recall": claimed.get("recall_before_miss"), "note": None}  # fmt: skip
    for rows, what in ((past, "scored"), (past[past.flagged == 1], "flagged")):
        loans, gone = rows.loan_id.nunique(), rows.loan_id[~rows.loan_id.isin(book.ids)].nunique()
        if gone > MISSING_SHARE * loans:  # those that ended badly may be the ones left out
            out["note"] = (
                f"{gone} of {loans} loans {what} in that time are not in the newest export. "
                "Keep finished, restructured and written-off loans in the export."
            )
            return out
    past = past[past.loan_id.isin(book.ids)]
    if len(past):
        days = np.unique(past.as_of)
        whole = assess(book, past, int(days[0]), int(days[-1]), day).counts["precision"]
        out |= {"from": to_iso(int(days[0])), "to": to_iso(int(days[-1])), "flags": whole["denominator"],
                "correct_flags": whole["numerator"]}  # fmt: skip
        # Problem loans that went bad while another model made the lists are not this model's misses.
        for part in np.split(days, np.flatnonzero(np.diff(days) > GAP_DAYS) + 1):
            start, end = int(part[0]), int(part[-1])
            found = assess(book, past[past.as_of.between(start, end)], start, end, day).counts["recall_before_miss"]
            out["problem_loans"] += found["denominator"]
            out["caught"] += found["numerator"]
    if out["expected_precision"] is None and out["expected_recall"] is None:
        out["note"] = "This model has no back-test report to compare with."
        return out
    pairs = (
        (out["correct_flags"], out["flags"], out["expected_precision"], "flags were right"),
        (out["caught"], out["problem_loans"], out["expected_recall"], "problem loans were flagged before the miss"),
    )
    measured = [x for x in pairs if x[1] >= MIN_CASES and x[2] is not None]
    if not measured:
        out["note"] = (
            f"A flag can be judged {MATURE_DAYS} days after it was made. So far {out['flags']} can be; "
            f"at least {MIN_CASES} are needed."
        )
        return out
    out["status"] = "ok"
    for hits, cases, expected, what in measured:
        if _best_case(hits, cases) < expected:
            out["status"] = "alert"
            text = f"Only {hits} of {cases} {what} ({hits / cases:.0%}). The model's report says {expected:.0%}."
            alerts.append({"check": "accuracy", "message": text})
    return out


# ---------- storage ----------

# Both start from the run shown for each date: the one asked for last.
_LISTS = sa.text("""
SELECT x.id, x.as_of, x.model_version_id, m.result
FROM (SELECT DISTINCT ON (as_of) id, as_of, model_version_id FROM scoring_run
      ORDER BY as_of, chosen_at DESC, id DESC) x
LEFT JOIN monitoring m ON m.run_id = x.id ORDER BY x.as_of DESC LIMIT 52""")
_PAST_SCORES = sa.text("""
SELECT s.loan_id, x.as_of, s.status, s.score, s.flagged::int
FROM (SELECT DISTINCT ON (as_of) id, as_of, model_version_id FROM scoring_run
      ORDER BY as_of, chosen_at DESC, id DESC) x
JOIN loan_score s ON s.run_id = x.id
WHERE x.model_version_id = :m AND x.as_of BETWEEN CAST(:a AS date) AND CAST(:b AS date)""")


def check_run(url: str, run_id: int, book: Portfolio, info: dict[str, Any]) -> int:
    """Check one scoring run and keep the result. Returns the number of alerts."""
    with db.engine(url).connect() as c:
        run = c.execute(
            sa.text("SELECT r.as_of, r.model_version_id AS model, m.report->'model'->'metrics' AS claimed "
                    "FROM scoring_run r JOIN model_version m ON m.id = r.model_version_id WHERE r.id = :i"),
            {"i": run_id},
        ).one()  # fmt: skip
        q = "SELECT loan_id, score, flagged::int AS flagged FROM loan_score WHERE run_id = :i AND status = 'scored'"
        scored = pd.DataFrame(c.execute(sa.text(q), {"i": run_id}).all(), columns=["loan_id", "score", "flagged"])
        day = to_day(run.as_of)
        last = day - MATURE_DAYS
        first = max(last - WINDOW_DAYS + 1, to_day(info["cutoff"]) + 1 if info.get("cutoff") else 0)
        rows = c.execute(_PAST_SCORES, {"m": run.model, "a": to_iso(first), "b": to_iso(last)}).all()
    past = pd.DataFrame(rows, columns=["loan_id", "as_of", "status", "score", "flagged"])
    past["as_of"] = np.array([to_day(d) for d in past.as_of], dtype=np.int64)
    alerts: Alerts = []
    inputs, scores = _drift(info.get("reference"), book.facts(day).merge(scored, on="loan_id"), alerts)
    result = {"inputs": inputs, "scores": scores, "freshness": _records(book, day, alerts),
              "accuracy": _accuracy(book, past, day, run.claimed or {}, alerts), "alerts": alerts}  # fmt: skip
    with db.engine(url).begin() as c:
        c.execute(
            sa.text("INSERT INTO monitoring (run_id, result) VALUES (:i, CAST(:r AS jsonb)) "
                    "ON CONFLICT (run_id) DO UPDATE SET result = excluded.result, checked_at = now()"),
            {"i": run_id, "r": json.dumps(result)},
        )  # fmt: skip
    return len(alerts)


def _model(c: sa.Connection, newest: Any, alerts: Alerts) -> dict[str, Any]:
    """Does the newest list still show a model that was rolled back?"""
    # The active model, the one it replaced, and so on. A model that was rolled back is not in this line; one that was
    # replaced by an approval is, and its list is simply waiting for the next run.
    q = (
        "WITH RECURSIVE line AS (SELECT id, previous_id, 0 AS step FROM model_version WHERE status = 'active' "
        "UNION ALL SELECT m.id, m.previous_id, step + 1 FROM model_version m JOIN line ON m.id = line.previous_id) "
        "SELECT id FROM line ORDER BY step"
    )
    line = c.execute(sa.text(q)).scalars().all()
    stuck = newest.model_version_id not in line
    if stuck:
        text = (
            f"The newest list still shows model {newest.model_version_id}, which was rolled back. If this stays for "
            f"more than a few minutes, run `weekly --as-of {newest.as_of}` on the server."
        )
        alerts.append({"check": "model", "message": text})
    return {"status": "alert" if stuck else "ok", "active_id": line[0], "note": None}


def latest(c: sa.Connection) -> dict[str, Any]:
    """The checks of the newest list, with its age today."""
    rows = c.execute(_LISTS).all()
    if not rows:
        return {"as_of": None, "run_id": None, "model_id": None, "alerts": [], "inputs": None, "scores": None,
                "freshness": None, "accuracy": None, "model": None, "history": []}  # fmt: skip
    # Counted first: the alerts added below depend on the day of looking.
    history = [
        {"as_of": r.as_of.isoformat(), "run_id": r.id, "alerts": len(r.result["alerts"]) if r.result else None,
         "score_shift": r.result["scores"]["shift"] if r.result else None}
        for r in rows
    ]  # fmt: skip
    top = rows[0]
    missing = {"status": "not_measured", "note": "This list was not checked. Score it again with `weekly`."}
    result: dict[str, Any] = top.result or {k: dict(missing) for k in ("inputs", "scores", "freshness", "accuracy")} | {
        "alerts": []
    }
    age = (dt.datetime.now(dt.UTC).date() - top.as_of).days
    result["freshness"]["list_age_days"] = age
    if age > LIST_DAYS:
        result["freshness"]["status"] = "alert"
        text = f"The newest list is {age} days old. Import this week's export."
        result["alerts"].append({"check": "freshness", "message": text})
    result["model"] = _model(c, top, result["alerts"])
    return {"as_of": top.as_of.isoformat(), "run_id": top.id, "model_id": top.model_version_id, **result,
            "history": history}  # fmt: skip
