"""The rules score, the trained model, and the choice between them (RSK-02, RSK-04, RSK-06, RSK-07)."""

from __future__ import annotations

import hashlib
import json
import pickle  # nosec B403 - see load_model
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score
from threadpoolctl import threadpool_limits

from mizan.asof import PROBLEM_DAYS, Portfolio
from mizan.dates import to_day
from mizan.evaluate import HORIZON, alerts
from mizan.monitor import reference
from mizan.reasons import explainable

SEED = 0
FEATURES = [
    "avg_days_late_last3", "avg_days_late_prev3", "lateness_change", "max_days_late_last6", "split_count_last6",
    "days_past_due", "instalments_due", "days_late_last1", "days_late_last2", "avg_days_late_all",
    "share_late_last6", "days_since_due", "frequency_months", "sector_code",
]  # fmt: skip


@dataclass(frozen=True)
class Settings:
    """Everything that shapes a training run; saved with the run."""

    target_precision: float = 0.68  # share of correct alerts the threshold aims for on validation data
    history_days: int = 4 * 365
    validation_days: int = 300
    step_days: int = 28
    min_problem_loans: int = 50  # decision D6: below this, ship the rules
    min_lift: float = 0.02  # average precision a trained model must add to be used
    default_rules_threshold: float = 0.42
    params: dict[str, Any] = field(
        default_factory=lambda: {
            "max_iter": 150,
            "learning_rate": 0.05,
            "max_leaf_nodes": 12,
            "min_samples_leaf": 60,
            "l2_regularization": 5.0,
            "early_stopping": False,
        }
    )


def rules_score(f: pd.DataFrame) -> np.ndarray:
    """Half for recent lateness, a quarter for getting later, a quarter for part payments."""
    late = np.clip(f.avg_days_late_last3.to_numpy(dtype=float) / 30, 0, 1)
    rising = np.clip(f.lateness_change.to_numpy(dtype=float) / 20, 0, 1)
    split = np.clip(f.split_count_last6.to_numpy(dtype=float) / 6, 0, 1)
    return 0.5 * late + 0.25 * rising + 0.25 * split


@dataclass
class Model:
    kind: str  # "rules" or "gbm"
    threshold: float
    sectors: list[str] = field(default_factory=list)
    clf: Any = None
    info: dict[str, Any] = field(default_factory=dict)

    def score(self, f: pd.DataFrame) -> np.ndarray:
        if self.kind == "rules":
            return np.round(rules_score(f), 6)
        with threadpool_limits(1):
            return np.round(self.clf.predict_proba(self.matrix(f))[:, 1], 6)

    def matrix(self, f: pd.DataFrame) -> np.ndarray:
        # Sector numbers are fixed at training time; a sector not seen then is treated as missing.
        code = f.sector.map({s: i for i, s in enumerate(self.sectors)}).to_numpy(dtype=float)
        return np.column_stack([code if c == "sector_code" else f[c].to_numpy(dtype=float) for c in FEATURES])


def _fit(x: np.ndarray, y: np.ndarray, s: Settings) -> Any:
    # One thread: sums are then always added in the same order, so a rerun gives the same model (MLO-02).
    with threadpool_limits(1):
        return HistGradientBoostingClassifier(**s.params, random_state=SEED).fit(x, y)


def _snapshot(book: Portfolio, missed: np.ndarray, days: range) -> pd.DataFrame:
    """Scorable loans on each day that have not yet missed the payment being predicted."""
    parts = []
    for t in days:
        f = book.facts(t)
        keep = f[(f.eligible & f.enough_history).to_numpy()]
        parts.append(keep.assign(day=t, loan=keep.index, missed=missed[keep.index]))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def choose_threshold(f: pd.DataFrame, score: np.ndarray, missed: np.ndarray, target: float) -> float | None:
    """Lowest threshold whose alerts on validation data are right often enough; None if none is."""
    ok = explainable(f)
    loan, day, score = f.loan.to_numpy()[ok], f.day.to_numpy()[ok], score[ok]
    best = None
    # From strict to loose. Stop looking once alerts are clearly poor, so a lucky dip far down is not chosen.
    for q in np.linspace(0.999, 0.80, 80):
        cut = float(np.quantile(score, q)) if len(score) else 1.0
        a = alerts(loan[score >= cut], day[score >= cut], missed)
        if len(a) < 20:
            continue
        precision = float(a.correct.mean())
        if precision >= target:
            best = cut
        elif precision < target - 0.10:
            break
    return best


def train(book: Portfolio, cutoff: str, mode: str = "auto", settings: Settings | None = None) -> Model:
    model, seen = _choose(book, cutoff, mode, settings or Settings())
    if seen.empty:  # too young a book to validate on; its state at the cut-off is the best there is
        seen = _snapshot(book, book.first_missed(to_day(cutoff)), range(to_day(cutoff), to_day(cutoff) + 1))
    if len(seen):
        score = model.score(seen)
        model.info["reference"] = reference(seen, score, (score >= model.threshold) & explainable(seen))
    return model


def _choose(book: Portfolio, cutoff: str, mode: str, s: Settings) -> tuple[Model, pd.DataFrame]:
    """The model to use, and what it was validated on."""
    end = to_day(cutoff)
    missed = book.first_missed(end)
    # The latest day whose 180-day outcome, plus 90 days for a problem to show, is complete at the cut-off.
    last = end - HORIZON - PROBLEM_DAYS
    val_start = last - s.validation_days
    fit_last = val_start - HORIZON - PROBLEM_DAYS

    val_weekly = _snapshot(book, missed, range(val_start, last + 1, 7))
    info: dict[str, Any] = {"cutoff": cutoff, "fit_as_of_until": fit_last, "validation_from": val_start,
                            "validation_to": last}  # fmt: skip
    if val_weekly.empty:
        return Model("rules", s.default_rules_threshold, info={**info, "choice": "no validation data"}), val_weekly
    ahead = val_weekly[val_weekly.missed > val_weekly.day]
    label = (ahead.missed <= ahead.day + HORIZON).to_numpy()
    problems = int(((missed >= val_start) & (missed <= last + HORIZON)).sum())
    ap = lambda v: float(average_precision_score(label, v)) if label.any() else 0.0  # noqa: E731

    rules = Model("rules", s.default_rules_threshold, info=info)
    cut = choose_threshold(val_weekly, rules.score(val_weekly), missed, s.target_precision)
    # Without a threshold that reaches the target, keep the documented default rather than a guess.
    rules.threshold = cut if cut is not None and problems >= s.min_problem_loans else s.default_rules_threshold
    info |= {"validation_problem_loans": problems, "validation_ap_rules": ap(rules.score(ahead))}
    if mode == "rules":
        info["choice"] = "rules requested"
        return rules, val_weekly
    if problems < s.min_problem_loans:
        info["choice"] = f"rules: only {problems} problem loans, {s.min_problem_loans} needed"
        return rules, val_weekly

    grid = _snapshot(book, missed, range(last - s.history_days, last + 1, s.step_days))
    grid = grid[grid.missed > grid.day]
    y = (grid.missed <= grid.day + HORIZON).to_numpy()
    gbm = Model("gbm", 1.0, sorted(book.loans.sector.unique()), info=info)
    early = (grid.day <= fit_last).to_numpy()
    if min(y[early].sum(), (~y[early]).sum()) < s.min_problem_loans:
        info["choice"] = "rules: too little training history"
        return rules, val_weekly
    x = gbm.matrix(grid)
    gbm.clf = _fit(x[early], y[early], s)
    info["validation_ap_model"] = ap(gbm.score(ahead))
    cut = choose_threshold(val_weekly, gbm.score(val_weekly), missed, s.target_precision)
    if info["validation_ap_model"] < info["validation_ap_rules"] + s.min_lift:
        info["choice"] = "rules: the trained model did not beat them on validation data"
        return rules, val_weekly
    if cut is None:
        info["choice"] = "rules: no threshold gave the trained model enough correct alerts on validation data"
        return rules, val_weekly
    gbm.threshold = cut
    # The threshold is settled; now learn from the validation months too.
    gbm.clf = _fit(x, y, s)
    info |= {"choice": "trained model beat the rules on validation data", "training_rows": len(y),
             "training_positive": int(y.sum())}  # fmt: skip
    return gbm, val_weekly


def _digest(blob: bytes, kind: str, threshold: float, info: dict[str, Any]) -> str:
    """Covers how the model was made too, so two rules models from different data are different versions."""
    return hashlib.sha256(blob + json.dumps([kind, threshold, info], sort_keys=True).encode()).hexdigest()


def save_model(m: Model, out: str | Path) -> str:
    """Write the model and return its SHA-256."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    blob = pickle.dumps({"sectors": m.sectors, "clf": m.clf}, protocol=5)
    digest = _digest(blob, m.kind, m.threshold, m.info)
    (out / "model.pkl").write_bytes(blob)
    meta = {"kind": m.kind, "threshold": m.threshold, "info": m.info, "sha256": digest}
    (out / "model.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return digest


def unpack(blob: bytes, meta: dict[str, Any], expected: str) -> Model:
    """Rebuild a model whose digest matches. A pickle can run code, so nothing is loaded before the check."""
    digest = _digest(blob, meta["kind"], meta["threshold"], meta["info"])
    if digest != expected:
        raise ValueError("model file does not match its recorded fingerprint")
    body = pickle.loads(blob)  # noqa: S301  # nosec B301 - digest checked above
    return Model(meta["kind"], meta["threshold"], body["sectors"], body["clf"], meta["info"])


def load_model(folder: str | Path) -> Model:
    folder = Path(folder)
    meta = json.loads((folder / "model.json").read_text(encoding="utf-8"))
    return unpack((folder / "model.pkl").read_bytes(), meta, meta["sha256"])
