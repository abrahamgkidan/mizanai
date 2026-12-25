"""E-RPT-01: the back-test report agrees with evals/run_evals.py on the same data."""

from __future__ import annotations

import hashlib
import json
import math
import re

import numpy as np
import pytest

from .support import ok, read_scores


def make_report(run_cli, book_dir, backtest, out):
    from run_evals import DATA_END, E, S

    ok(run_cli("report", "--data", book_dir, "--backtest", backtest, "--from", S, "--to", E, "--data-end", DATA_END, "--out", out))
    return json.loads((out / "report.json").read_text()), (out / "report.html").read_text(encoding="utf-8")


def yardstick(book_dir, frame):
    from common import Book
    from run_evals import score

    return score(Book(book_dir), frame.copy())


def assert_same(got, want):
    assert set(want) <= set(got), "report.json must use the metric names of evals/run_evals.py"
    for k, v in want.items():
        if math.isnan(v):
            assert got[k] is None or math.isnan(got[k]), k
        else:
            assert got[k] == pytest.approx(v, abs=5e-4 + 1e-9), k


@pytest.fixture(scope="module")
def noisy(book_dir, rules_backtest, tmp_path_factory):
    """A made-up 'model': random scores and flags, so alerts hit and miss at every distance from the event."""
    from common import Book
    from run_evals import o

    p, g, book = read_scores(rules_backtest), np.random.default_rng(5), Book(book_dir)
    scored = p.status == "scored"
    p.loc[scored, "score"] = np.round(g.random(int(scored.sum())), 6)
    p["flagged"] = (scored & (p.score >= 0.96)).astype(int)
    p["evidence"] = "[]"
    for d, rows in p[p.flagged == 1].groupby("as_of"):
        dpd = book.facts(o(d)).days_past_due
        for i, lid in rows.loan_id.items():
            p.at[i, "evidence"] = json.dumps([{"metric": "days_past_due", "value": float(dpd[book.row[lid]])}])
    out = tmp_path_factory.mktemp("noisy") / "p.csv"
    p.to_csv(out, index=False)
    run = json.loads(rules_backtest.with_name(rules_backtest.name + ".run.json").read_text())
    run["output_sha256"] = hashlib.sha256(out.read_bytes()).hexdigest()
    out.with_name(out.name + ".run.json").write_text(json.dumps(run))
    return out


@pytest.fixture(scope="module")
def made(run_cli, book_dir, noisy, tmp_path_factory):
    return make_report(run_cli, book_dir, noisy, tmp_path_factory.mktemp("report") / "r")


def test_model_figures_equal_the_eval(made, book_dir, noisy):
    """RPT-01, E-RPT-01: all measures, including lead time and days ahead of the watch list, to 3 decimals."""
    want = yardstick(book_dir, read_scores(noisy))
    assert want["alerts"] > 50 and 0 < want["recall_before_miss"] < 1 and 0 < want["precision"] < 1, "weak test data"
    assert_same(made[0]["model"]["metrics"], want)


def test_rules_baseline_is_shown_beside_the_model(made, book_dir, rules_backtest):
    """RPT-02, E-RPT-01: the baseline equals a back-test of the shipped rules on the same data."""
    assert_same(made[0]["rules"]["metrics"], yardstick(book_dir, read_scores(rules_backtest)))


def test_counts_stand_behind_every_percentage(made):
    """RPT-02, E-RPT-01: numerators and denominators, in the file and on the page."""
    report, html = made
    for side in ("model", "rules"):
        m, counts = report[side]["metrics"], report[side]["counts"]
        for k in ("precision", "recall_before_miss", "recall_30d_before_miss"):
            n, d = counts[k]["numerator"], counts[k]["denominator"]
            assert isinstance(n, int) and isinstance(d, int) and 0 <= n <= d
            assert m[k] == pytest.approx(n / d if d else 0, abs=5e-4 + 1e-9)
            assert re.search(rf"(?<!\d){n}(?!\d)", html) and re.search(rf"(?<!\d){d}(?!\d)", html), (side, k)
        assert counts["precision"]["denominator"] == m["alerts"]
        assert counts["recall_before_miss"]["denominator"] == counts["recall_30d_before_miss"]["denominator"] == m["problem_loans"]


def test_missed_problem_loans_are_listed(made, book_dir, noisy):
    """RPT-02: each problem loan not flagged in the 180 days before its first missed payment is named."""
    from common import HORIZON, Book
    from run_evals import DATA_END, o

    report, html = made
    c = report["model"]["counts"]["recall_before_miss"]
    missed = [x["loan_id"] for x in report["missed_problem_loans"]]
    assert len(missed) == len(set(missed)) == c["denominator"] - c["numerator"] > 0
    book, p = Book(book_dir), read_scores(noisy)
    y = book.problems(o(DATA_END))
    for lid in missed:
        miss = y[book.row[lid]]
        flags = [o(d) for d in p.as_of[(p.loan_id == lid) & (p.flagged == 1)]]
        assert not [t for t in flags if miss - HORIZON <= t < miss], lid
        assert lid in html


def test_report_with_no_flags(run_cli, book_dir, noisy, tmp_path):
    """RPT-02: a system that flags nothing gets an honest report: no alerts, every problem loan missed."""
    p = read_scores(noisy)
    p["flagged"], p["evidence"] = 0, "[]"
    p.to_csv(tmp_path / "none.csv", index=False)
    report, _ = make_report(run_cli, book_dir, tmp_path / "none.csv", tmp_path / "r")
    assert_same(report["model"]["metrics"], yardstick(book_dir, p))
    assert len(report["missed_problem_loans"]) == report["model"]["metrics"]["problem_loans"] > 0


def test_page_loads_nothing_from_outside(made):
    """SEC-04: no external script, style, font or image."""
    assert not re.search(r"""(src|href)\s*=\s*["']?\s*(https?:)?//|url\(\s*["']?(https?:)?//|@import""", made[1], re.I)


def test_api_serves_the_registered_report(bank, run_cli, made, rules_model, tmp_path):
    """RPT-01, contract: the performance page shows the active model's report.json unchanged."""
    f = tmp_path / "report.json"
    f.write_text(json.dumps(made[0]))
    ok(run_cli("model", "register", "--model", rules_model, "--report", f, "--approve-as", "risk_lead",
               env={"MIZAN_DATABASE_URL": bank.db_url}))
    assert bank.get("risk_lead", "/reports/performance") == json.loads(f.read_text())
