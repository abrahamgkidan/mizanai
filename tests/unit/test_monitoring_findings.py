"""Faults the review of monitoring and rollback found (MLO-03 to MLO-05). Each one must stay closed."""

import json
from types import SimpleNamespace

import pandas as pd
import pytest
import sqlalchemy as sa
from test_review_findings import DAY, add_model, full_report, site  # noqa: F401

from mizan import db, jobs, monitor
from mizan.asof import Portfolio
from mizan.dates import to_day
from mizan.ingest import read_batch


def change(url, act, model):
    with db.engine(url).begin() as c:
        act(c, model, "risk_lead")


def test_a_rollback_while_scoring_wins(site, monkeypatch):  # noqa: F811
    """The list being made when the lead rolls back must not end up on screen from the model just rolled back."""
    url, real, used = site["url"], jobs.score_day, []
    change(url, jobs.approve_model, third := add_model(url, site["tmp"] / "m3", 0.3, "third"))

    def slow(book, model, day):
        used.append(model.threshold)
        if len(used) == 1:
            change(url, jobs.rollback_model, third)
        return real(book, model, day)

    monkeypatch.setattr(jobs, "score_day", slow)
    run = jobs.run_weekly(url, "2025-03-24")
    with db.engine(url).connect() as c:
        by = c.execute(sa.text("SELECT model_version_id FROM scoring_run WHERE id = :i"), {"i": run}).scalar()
    assert by == site["first"]
    assert used[0] == 0.3 and len(used) == 2


def test_a_list_left_on_a_rolled_back_model_raises_an_alert(site):  # noqa: F811
    url = site["url"]
    look = lambda: site["call"]("risk_lead", "GET", "/monitoring").json()  # noqa: E731
    jobs.run_weekly(url, DAY)
    change(url, jobs.approve_model, fourth := add_model(url, site["tmp"] / "m4", 0.31, "fourth"))
    assert look()["model"]["status"] == "ok"  # approved, not used yet
    jobs.run_weekly(url, DAY)
    change(url, jobs.rollback_model, fourth)
    assert [x["check"] for x in look()["alerts"]].count("model") == 1  # and no worker is running
    change(url, jobs.approve_model, add_model(url, site["tmp"] / "m6", 0.33, "sixth"))
    assert look()["model"]["status"] == "alert"  # the list is still from the model rolled back
    jobs.run_pending(url)
    assert look()["model"]["status"] == "ok"
    for n in (7, 8):
        change(url, jobs.approve_model, add_model(url, site["tmp"] / f"m{n}", 0.33 + n / 100, str(n)))
    assert look()["model"]["status"] == "ok"  # replaced twice, never rolled back


def test_only_a_full_report_can_be_registered(site):  # noqa: F811
    add_model(site["url"], folder := site["tmp"] / "m5", 0.32, "fifth")
    sha = json.loads((folder / "model.json").read_text())["sha256"]
    for bad in ({"model_sha256": sha}, {**full_report(sha), "period": None}, {**full_report(sha), "model": {}}):
        with pytest.raises(ValueError, match="not a full"):
            jobs.register_model(site["url"], folder, bad, "test")


def test_only_what_this_model_could_see_is_judged(book_dir, monkeypatch):
    book, spans = Portfolio(read_batch(book_dir).tables), []

    def judge(b, pred, start, end, day):
        spans.append((start, end))
        n = {"numerator": 5, "denominator": 10}
        return SimpleNamespace(counts={"precision": n, "recall_before_miss": n})

    monkeypatch.setattr(monitor, "assess", judge)
    weeks = [to_day("2024-01-01") + 7 * i for i in (0, 1, 2, 30, 31)]
    rows = [(x, w, "scored", 0.5, 1) for w in weeks for x in book.ids[:20]]
    past = pd.DataFrame(rows, columns=["loan_id", "as_of", "status", "score", "flagged"])
    claimed, day = {"precision": 0.5, "recall_before_miss": 0.5}, to_day("2025-06-30")
    out = monitor._accuracy(book, past, day, claimed, [])
    assert spans == [(weeks[0], weeks[-1]), (weeks[0], weeks[2]), (weeks[3], weeks[4])]
    assert (out["flags"], out["problem_loans"], out["status"]) == (10, 20, "ok")

    past.loc[past.loan_id.isin(book.ids[:2]), "loan_id"] += "-gone"
    out = monitor._accuracy(book, past, day, claimed, [])
    assert out["status"] == "not_measured" and out["note"].startswith("2 of 20 loans")
    assert "no back-test report" in monitor._accuracy(book, past.iloc[:0], day, {}, [])["note"]
