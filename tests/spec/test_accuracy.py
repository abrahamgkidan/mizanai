"""E-MLO-02: realised accuracy of past flags, against evals/common.py and the approved report (MLO-03).

Two rules models are approved one after the other. They score alike, but the second one's report promises far more
than happens. The lists are from 2024 and 2025, so they are also old by today's date.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pandas as pd
import pytest

from . import support as s

FROM, TO, SOON, NOW = "2024-01-08", "2024-10-07", "2024-10-14", "2025-07-07"  # TO is 273 days before NOW, SOON 266
LATER = "2024-06-24"  # first list of the second model


@pytest.fixture(scope="module")
def past(wide_book, tmp_path_factory):
    """The loans of the wide book with some lateness in 2024, as known on NOW."""
    from common import Book
    from run_evals import o, truncate

    tables, d = wide_book[0], tmp_path_factory.mktemp("past")
    truncate(wide_book[1], d / "all", NOW)
    b = Book(d / "all")
    y, recent = b.problems(o(NOW)), (b.D >= o(FROM) - 60) & (b.D <= o(TO))
    late = (recent & (np.minimum(b.P, o(NOW)) - b.D >= 14)).any(1)
    keep = set(b.ids[late | ((y >= o(FROM)) & (y <= o(TO) + 180))])
    (d / "data").mkdir()
    for name in tables:
        t = pd.read_csv(d / "all" / f"{name}.csv")
        t[t.loan_id.isin(keep)].to_csv(d / "data" / f"{name}.csv", index=False)
    return d / "data"


@pytest.fixture(scope="module")
def judged(db_url, run_cli, past, wide_rules_model, wide_train_dir, tmp_path_factory):
    """GET /monitoring at each step: `alone`, only the newest list; `first`, a past year too; `waiting`, the second model
    is approved; `second`, it has scored; `rolled`, it is rolled back; `restored`, the worker has run; `smaller`, a
    newer import lacks an eighth of the loans."""
    from fastapi.testclient import TestClient
    from mizan.api import create_app
    from mizan.jobs import run_pending

    d, env = tmp_path_factory.mktemp("accuracy"), {"MIZAN_DATABASE_URL": db_url}
    weekly = lambda *a: s.ok(run_cli("weekly", "--as-of", *a, env=env))  # noqa: E731
    with ThreadPoolExecutor(3) as pool:
        other = pool.submit(run_cli, "train", "--data", wide_train_dir, "--cutoff", "2023-11-30", "--model", d / "m2", "--mode", "rules")
        report = pool.submit(s.make_report, run_cli, past, wide_rules_model, d, FROM, TO, NOW)
        s.create_users(run_cli, env, ("risk_lead",))
        s.ok(run_cli("import", "--data", past, env=env))
        honest, _ = report.result(), s.ok(other.result())
    s.ok(s.register(run_cli, env, wide_rules_model, honest, "risk_lead"))
    with TestClient(create_app(db_url), base_url="https://testserver") as client:
        desk = s.Bank(client, db_url, past, NOW, 1)
        look = lambda: desk.get("risk_lead", "/monitoring")  # noqa: E731
        weekly(NOW)
        alone = look()
        weekly(SOON, "--weeks", 41)
        weekly(NOW)  # the same run again
        first = look()

        r = json.loads(honest.read_text().replace(s.model_hash(wide_rules_model), s.model_hash(d / "m2")))
        side = r["model"]
        side["metrics"].update(alerts=200, problem_loans=200, precision=0.99, recall_before_miss=0.99, recall_30d_before_miss=0.99)
        for k in ("precision", "recall_before_miss", "recall_30d_before_miss"):
            side["counts"][k] = {"numerator": 198, "denominator": 200}
        side["ci95"].update(precision=[0.97, 1.0], recall_before_miss=[0.97, 1.0])
        side.update(correct_flags=198, unneeded_flags=2)
        (d / "flattering.json").write_text(json.dumps(r))
        s.ok(s.register(run_cli, env, d / "m2", d / "flattering.json", "risk_lead"))
        waiting = look()
        weekly(SOON, "--weeks", 17)
        weekly(NOW)
        second = look()

        assert desk.call("risk_lead", "POST", f"/models/{second['model_id']}/rollback").status_code == 200
        rolled = look()
        run_pending(db_url)
        restored = look()

        (d / "smaller").mkdir()
        for f in past.glob("*.csv"):
            t = pd.read_csv(f)
            t[t.loan_id.str[1:].astype(int) % 8 != 0].to_csv(d / "smaller" / f.name, index=False)
        s.ok(run_cli("import", "--data", d / "smaller", env=env))
        weekly(NOW)
        yield SimpleNamespace(alone=alone, first=first, waiting=waiting, second=second, rolled=rolled, restored=restored,
                              smaller=look(), desk=desk, honest=json.loads(honest.read_text()))


def yardstick(judged, monitoring, start):
    """The measures of SPEC section 5 over the stored flags of that model, by the independent scorer."""
    import run_evals
    from common import Book

    q = ("select distinct r.as_of::text as_of, l.loan_id, l.status, l.score, l.flagged::int flagged from loan_score l "
         "join scoring_run r on r.id = l.run_id where r.model_version_id = :m and r.as_of between :a and :b")
    rows = [dict(r._mapping) for r in judged.desk.sql(q, m=monitoring["model_id"], a=start, b=TO)]
    p = pd.DataFrame(rows)
    assert p.as_of.min() == start and p.as_of.max() == TO and not p.duplicated(["as_of", "loan_id"]).any()
    with mock.patch.multiple(run_evals, S=start, E=TO, DATA_END=NOW):
        r = run_evals.score(Book(judged.desk.data), p)
    return {
        "flags": r["alerts"],
        "correct_flags": round(r["precision"] * r["alerts"]),
        "problem_loans": r["problem_loans"],
        "caught": round(r["recall_before_miss"] * r["problem_loans"]),
    }


def test_not_measured_with_too_few_flags(judged):
    """MLO-03, contract: only one list, made today; there is nothing to judge yet, and the note says so."""
    a = judged.alone["accuracy"]
    assert a["status"] == "not_measured" and a["note"]
    assert "accuracy" not in {x["check"] for x in judged.alone["alerts"]}


def test_figures_equal_the_yardstick(judged):
    """MLO-03, E-MLO-02: alerts, correct ones, problem loans and those caught, over the 40 lists old enough to judge."""
    a, want = judged.first["accuracy"], yardstick(judged, judged.first, FROM)
    assert min(want["flags"], want["problem_loans"]) >= 20 and 0 < want["correct_flags"] < want["flags"], "weak test data"
    assert 0 < want["caught"] < want["problem_loans"], "weak test data"
    assert {k: a[k] for k in want} == want
    assert (a["from"], a["to"]) == (FROM, TO), "the list of 266 days ago is too young"


def test_no_alert_when_the_report_holds(judged):
    """MLO-03, E-MLO-02: the past year went as the approved report says."""
    a, claims = judged.first["accuracy"], judged.honest["model"]["metrics"]
    assert a["status"] == "ok" and "accuracy" not in {x["check"] for x in judged.first["alerts"]}
    assert a["expected_precision"] == pytest.approx(claims["precision"], abs=1e-3)
    assert a["expected_recall"] == pytest.approx(claims["recall_before_miss"], abs=1e-3)


def test_repeated_run_is_checked_again(judged):
    """MLO-03, contract: the newest list was scored twice with the same data; the later result replaces the first."""
    assert judged.alone["accuracy"]["status"] != judged.first["accuracy"]["status"] == "ok"
    assert [h["as_of"] for h in judged.first["history"]].count(NOW) == 1
    assert len(judged.first["history"]) == 42


def test_alert_when_outcomes_are_far_worse_than_the_report(judged):
    """MLO-03, E-MLO-02: the approved report claims 99%; about half the flags were right."""
    m = judged.second
    assert m["model_id"] != judged.first["model_id"]
    assert m["accuracy"]["status"] == "alert" and "accuracy" in {x["check"] for x in m["alerts"]}
    assert (m["accuracy"]["expected_precision"], m["accuracy"]["expected_recall"]) == (0.99, 0.99)


def test_only_lists_of_this_model_are_judged(judged):
    """MLO-03, contract: the period starts at the second model's first list. One measure with 20 cases is enough."""
    a, want = judged.second["accuracy"], yardstick(judged, judged.second, LATER)
    assert want["flags"] >= 20 > want["problem_loans"] > 0, "weak test data"
    assert {k: a[k] for k in want} == want
    assert (a["from"], a["to"]) == (LATER, TO)


def test_old_list_raises_a_freshness_alert(judged):
    """MLO-03, contract: the records were up to date on the day of the list, but that day is long ago. The history
    keeps what was found when the list was made, so it leaves this alert out."""
    for m in (judged.first, judged.second):
        f = m["freshness"]
        assert f["days_behind"] <= 7 and f["list_age_days"] > 10 and f["status"] == "alert"
        others = [a for a in m["alerts"] if a["check"] != "freshness"]
        assert len(m["alerts"]) == len(others) + 1
        assert m["history"][0]["alerts"] == len(others)


def test_list_of_a_model_rolled_back_raises_an_alert(judged):
    """MLO-03, MLO-05, contract: until the list is scored again. A model approved but not yet used is no alert."""
    old, new = judged.first["model_id"], judged.second["model_id"]
    steps = [(m["model_id"], m["model"]["status"], m["model"]["active_id"]) for m in
             (judged.first, judged.waiting, judged.second, judged.rolled, judged.restored)]
    assert steps == [(old, "ok", old), (old, "ok", new), (new, "ok", new), (new, "alert", old), (old, "ok", old)]
    assert [a["check"] for a in judged.rolled["alerts"]].count("model") == 1
    for m in (judged.first, judged.waiting, judged.second, judged.restored):
        assert "model" not in {a["check"] for a in m["alerts"]}


def test_not_measured_when_loans_are_missing_from_the_batch(judged):
    """MLO-03, contract: outcomes of an eighth of the scored loans are unknown, so there is no verdict; the note counts them."""
    before, a = judged.restored["accuracy"], judged.smaller["accuracy"]
    assert before["status"] != "not_measured" and before["flags"] >= 30, "weak test data"
    assert a["status"] == "not_measured" and re.search(r"\d", a["note"])
    assert "accuracy" not in {x["check"] for x in judged.smaller["alerts"]}
