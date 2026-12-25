"""Builder's tests for choices the spec leaves open."""

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from mizan.asof import Portfolio
from mizan.commands.offline import known_by
from mizan.dates import to_day
from mizan.ingest import read_batch
from mizan.model import Settings, load_model, save_model, train
from mizan.reasons import candidates
from mizan.scoring import score_day

CUT = "2023-12-31"
ROOT = Path(__file__).resolve().parents[2]
SMALL = Settings(min_problem_loans=20)


@pytest.fixture(scope="module")
def book_dir(tmp_path_factory):
    """Large enough for a trained model to be chosen on merit."""
    out = tmp_path_factory.mktemp("core") / "data"
    make = [sys.executable, str(ROOT / "evals/generate_synthetic.py"), "--out", str(out), "--seed", "21"]
    subprocess.run([*make, "--loans", "1500"], check=True)
    return out


@pytest.fixture(scope="module")
def batch(book_dir):
    return read_batch(book_dir)


@pytest.fixture(scope="module")
def trained(batch):
    m = train(Portfolio(known_by(batch, to_day(CUT))), CUT, settings=SMALL)
    assert m.kind == "gbm", m.info
    return m


def test_training_ignores_later_records(book_dir, trained, tmp_path):
    """RSK-03, RSK-07: training on the whole export gives the model trained on what was known at the cut-off."""
    for name, col in {"loans": "disbursed_at", "payments": "recorded_at", "events": "event_date",
                      "watchlist": "entered_at", "schedule": None}.items():  # fmt: skip
        t = pd.read_csv(book_dir / f"{name}.csv", dtype=str)
        (t if col is None else t[t[col] <= CUT]).to_csv(tmp_path / f"{name}.csv", index=False)
    # the schedule of a loan not yet made is not knowable either
    loans, plan = (pd.read_csv(tmp_path / f"{n}.csv", dtype=str) for n in ("loans", "schedule"))
    plan[plan.loan_id.isin(loans.loan_id)].to_csv(tmp_path / "schedule.csv", index=False)
    then = train(Portfolio(read_batch(tmp_path).tables), CUT, settings=SMALL)
    assert save_model(then, tmp_path / "a") == save_model(trained, tmp_path / "b")
    assert trained.info["fit_as_of_until"] + 270 <= trained.info["validation_from"]
    assert trained.info["validation_to"] + 270 <= to_day(CUT)


def test_same_inputs_same_trained_model(batch, trained, tmp_path):
    """MLO-02"""
    again = train(Portfolio(known_by(batch, to_day(CUT))), CUT, settings=SMALL)
    book, day = Portfolio(batch.tables), to_day("2024-06-03")
    assert score_day(book, trained, day).rows.equals(score_day(book, again, day).rows)
    assert save_model(trained, tmp_path / "a") == save_model(again, tmp_path / "b")


def test_altered_model_file_is_refused(trained, tmp_path):
    """A pickle can run code, so a changed file must never be loaded."""
    save_model(trained, tmp_path)
    f = tmp_path / "model.pkl"
    f.write_bytes(f.read_bytes() + b"x")
    with pytest.raises(ValueError, match="fingerprint"):
        load_model(tmp_path)
    save_model(trained, tmp_path)
    meta = json.loads((tmp_path / "model.json").read_text())
    (tmp_path / "model.json").write_text(json.dumps({**meta, "threshold": 0.01}))
    with pytest.raises(ValueError, match="fingerprint"):
        load_model(tmp_path)


def test_recent_split_is_not_quoted(batch):
    """EXP-02: the other part of a split payment may still be unrecorded, so the count could change."""
    book = Portfolio(batch.tables)
    seen = 0
    for day in range(to_day("2023-01-02"), to_day("2024-01-01"), 7):
        f = book.facts(day)
        fresh = f.split_unsettled
        seen += int(fresh.sum())
        assert not candidates(f).loc[fresh, "SPLIT"].any()
    assert seen


def test_unknown_sector_can_still_be_scored(batch, trained):
    tables = {**batch.tables, "loans": batch.tables["loans"].assign(sector="space_travel")}
    rows = score_day(Portfolio(tables), trained, to_day("2024-06-03")).rows
    assert (rows.status == "scored").any() and rows.score.between(0, 1).all()
