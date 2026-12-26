"""E-MLO-02: injected drift raises the right alert, and an unchanged book raises none (MLO-03).

The synthetic data ends in the past, so its lists are old by today's date, which is an alert in itself. Here a
snapshot of the book, as known on `SNAPSHOT`, is moved so that it was taken yesterday. Accuracy is in test_accuracy.py.
"""

from __future__ import annotations

import datetime as dt
import json
import re

import numpy as np
import pandas as pd
import pytest

from . import support as s

SNAPSHOT = pd.Timestamp("2024-06-03")
AS_OF = pd.Timestamp(dt.date.today()) - pd.Timedelta(days=1)
DAY = pd.Timedelta(days=1)
CHECKS = ("inputs", "scores", "freshness", "accuracy", "model")
KEYS = {
    "inputs": {"status", "loans", "limit", "items", "note"},
    "scores": {"status", "loans", "limit", "shift", "flagged", "expected_flagged", "note"},
    "freshness": {"status", "last_record", "days_behind", "list_age_days", "note"},
    "accuracy": {"status", "from", "to", "flags", "correct_flags", "expected_precision", "problem_loans", "caught", "expected_recall", "note"},
    "model": {"status", "active_id", "note"},
}


# --- drift ---------------------------------------------------------------------------------------------------------


def pay_later(days):
    """Every borrower pays the instalments of the last three months this many days later."""

    def change(t):
        due = t["payments"].merge(t["schedule"], on=["loan_id", "instalment_no"], how="left").due_date
        late = (due > SNAPSHOT - 95 * DAY).to_numpy()
        for c in ("paid_at", "recorded_at"):
            t["payments"].loc[late, c] += days * DAY

    return change


def more_mining(t):
    g = np.random.default_rng(0)
    t["loans"].loc[g.random(len(t["loans"])) < 0.6, "sector"] = "mining"


def records_stop(t):
    """No record for the last ten days. In a small branch, because scoring refuses a date with many unrecorded instalments."""
    t["payments"] = t["payments"][t["payments"].recorded_at <= SNAPSHOT - 10 * DAY]
    t["loans"] = t["loans"][t["loans"].loan_id < "L00060"]


DRIFT = {
    "stable": lambda t: None,
    "slightly_late": pay_later(6),
    "very_late": pay_later(18),
    "sectors": more_mining,
    "stopped": records_stop,
}


def snapshot(tables, change, out):
    """The first 1,000 loans as known on SNAPSHOT after `change`, with every date moved so that SNAPSHOT is AS_OF."""
    t = {k: v[v.loan_id < "L01000"].reset_index(drop=True) for k, v in tables.items()}
    change(t)
    known = {"loans": "disbursed_at", "payments": "recorded_at", "events": "event_date", "watchlist": "entered_at"}
    for k, c in known.items():
        t[k] = t[k][t[k][c] <= SNAPSHOT]
    last = t["schedule"].groupby("loan_id").due_date.max()
    open_ = set(last.index[last > SNAPSHOT - 60 * DAY]) & set(t["loans"].loan_id)  # the others can no longer be scored
    for k in t:
        t[k] = t[k][t[k].loan_id.isin(open_)].copy()
        for c in t[k].select_dtypes("datetime").columns:
            t[k][c] += AS_OF - SNAPSHOT
    from generate_synthetic import write

    write(t, out)
    return out


@pytest.fixture(scope="module")
def desk(db_url, run_cli, wide_rules_model, wide_book, book_dir, tmp_path_factory):
    """`desk.look(name)`: GET /monitoring after that drift was imported and scored. `desk.printed`: `mizan monitor` then,
    for some of them, since each command takes seconds."""
    from fastapi.testclient import TestClient
    from mizan.api import create_app

    d, env = tmp_path_factory.mktemp("monitoring"), {"MIZAN_DATABASE_URL": db_url}
    s.create_users(run_cli, env, ("risk_lead",))
    report = s.make_report(run_cli, book_dir, wide_rules_model, d, "2024-01-01", "2024-06-24", "2025-12-31")
    s.ok(s.register(run_cli, env, wide_rules_model, report, "risk_lead"))
    with TestClient(create_app(db_url), base_url="https://testserver") as client:
        desk = s.Bank(client, db_url, d, s.iso(AS_OF), 1)
        desk.seen, desk.printed = {}, {}
        desk.env = env

        def monitoring(name):
            desk.seen[name] = desk.get("risk_lead", "/monitoring")
            if name in ("before", "stable", "slightly_late"):
                desk.printed[name] = run_cli("monitor", env=env)
            return desk.seen[name]

        def look(name):
            if name not in desk.seen:
                s.ok(run_cli("import", "--data", snapshot(wide_book[0], DRIFT[name], d / name), env=env))
                s.ok(run_cli("weekly", "--as-of", desk.as_of, "--weeks", 2 if name == "stable" else 1, env=env))
                monitoring(name)
            return desk.seen[name]

        desk.monitoring, desk.look = monitoring, look
        monitoring("before")
        yield desk


def facts(desk, name):
    """The loans that must have been scored, from the yardstick."""
    from common import Book
    from run_evals import o

    f = Book(desk.data / name).facts(o(AS_OF))
    return f[f.eligible & (f.instalments_due >= 3)]


def status(m):
    return {c: m[c]["status"] for c in CHECKS}


def test_before_the_first_run(desk):
    """MLO-03, contract: nothing to describe yet; the command does not call that healthy."""
    m = desk.seen["before"]
    assert [m[k] for k in ("as_of", *CHECKS)] == [None] * 6
    assert m["alerts"] == [] == m["history"]
    assert desk.printed["before"].returncode == 1


def test_stable_book_raises_no_alert(desk):
    """MLO-03, E-MLO-02: over 500 loans that behave as in the validation period, in a fresh list."""
    m = desk.look("stable")
    assert m["as_of"] == desk.as_of and m["alerts"] == []
    assert status(m) == {"inputs": "ok", "scores": "ok", "freshness": "ok", "accuracy": "not_measured", "model": "ok"}
    assert {c: set(m[c]) for c in CHECKS} == KEYS
    assert m["accuracy"]["note"], "it says why it was not measured"
    assert desk.printed["stable"].returncode == 0, desk.printed["stable"].stdout


def test_figures_are_those_of_the_list(desk):
    """MLO-03, contract: loans, flags and dates equal what the yardstick and the stored list give."""
    m, f = desk.look("stable"), facts(desk, "stable")
    assert m["inputs"]["loans"] == m["scores"]["loans"] == len(f) >= 120
    flagged = "select count(*) from loan_score where run_id = :r and flagged"
    assert m["scores"]["flagged"] == desk.sql(flagged, r=m["run_id"])[0][0]
    assert m["model_id"] == m["model"]["active_id"] == desk.get("risk_lead", "/models")[0]["id"]
    last = pd.read_csv(desk.data / "stable" / "payments.csv").recorded_at.max()
    assert m["freshness"]["last_record"] == last
    assert m["freshness"]["days_behind"] == (AS_OF - pd.Timestamp(last)).days
    assert m["freshness"]["list_age_days"] in (1, 2)  # 2 if midnight passed since the tests started


def test_inputs_that_only_grow_older_are_left_out(desk):
    """MLO-03, contract: the lateness measures and the sector are watched, the age of the loans is not."""
    names = [i["name"] for i in desk.look("stable")["inputs"]["items"]]
    assert "avg_days_late_last3" in names and [n for n in names if "sector" in n]
    assert not [n for n in names if "instalments_due" in n or "since" in n]


def test_history_has_each_date_once(desk):
    """MLO-03, contract: newest first, with what was found when each list was made."""
    m = desk.look("stable")
    assert [h["as_of"] for h in m["history"]] == [desk.as_of, s.iso(AS_OF - 7 * DAY)]
    top = {"as_of": desk.as_of, "run_id": m["run_id"], "alerts": 0, "score_shift": m["scores"]["shift"]}
    assert m["history"][0] == top and m["history"][1]["alerts"] == 0


def test_later_payments_raise_an_inputs_alert(desk):
    """MLO-03, E-MLO-02: six days later across the book; the input that moved is named."""
    m = desk.look("slightly_late")
    items = {i["name"]: i for i in m["inputs"]["items"]}
    assert m["inputs"]["status"] == items["avg_days_late_last3"]["status"] == "alert"
    assert "inputs" in {a["check"] for a in m["alerts"]}
    assert m["freshness"]["status"] == "ok"
    assert m["history"][0]["as_of"] == desk.as_of and m["history"][0]["alerts"] == len(m["alerts"]) > 0
    assert [h["as_of"] for h in m["history"]].count(desk.as_of) == 1, "only the run that is shown"


def test_jump_in_flags_raises_a_scores_alert(desk):
    """MLO-03, E-MLO-02: eighteen days later; scores shift and far more loans are flagged than expected."""
    m = desk.look("very_late")
    c = m["scores"]
    assert c["status"] == "alert" and "scores" in {a["check"] for a in m["alerts"]}
    assert c["shift"] >= c["limit"] == 0.25
    assert c["flagged"] > 3 * c["expected_flagged"] and c["flagged"] - c["expected_flagged"] >= 10


def test_changed_sector_mix_raises_an_inputs_alert_only(desk):
    """MLO-03, E-MLO-02: the alert points at the sector; the rules score does not use it and has not moved."""
    m = desk.look("sectors")
    alerted = [i["name"] for i in m["inputs"]["items"] if i["status"] == "alert"]
    assert alerted and all("sector" in n for n in alerted)
    assert {a["check"] for a in m["alerts"]} == {"inputs"}
    assert (m["scores"]["status"], m["freshness"]["status"]) == ("ok", "ok")


def test_payment_records_that_stop_raise_a_freshness_alert(desk):
    """MLO-03, E-MLO-02: nothing recorded for ten days while instalments kept falling due."""
    m = desk.look("stopped")
    last = pd.read_csv(desk.data / "stopped" / "payments.csv").recorded_at.max()
    assert m["freshness"]["status"] == "alert" and "freshness" in {a["check"] for a in m["alerts"]}
    assert m["freshness"]["last_record"] == last
    assert m["freshness"]["days_behind"] == (AS_OF - pd.Timestamp(last)).days >= 10


@pytest.mark.parametrize("name", DRIFT)
def test_alerts_match_the_checks(desk, name):
    """MLO-03, contract: an entry for each check on alert and for no other; items follow the limit; the command agrees."""
    m, done = desk.look(name), desk.printed.get(name)
    assert {a["check"] for a in m["alerts"]} == {c for c, v in status(m).items() if v == "alert"}
    assert all(a["message"] for a in m["alerts"])
    assert m["inputs"]["limit"] == 0.25
    for i in m["inputs"]["items"]:
        assert i["status"] == ("alert" if i["shift"] >= 0.25 else "ok"), i
    assert (m["inputs"]["status"] == "alert") == any(i["status"] == "alert" for i in m["inputs"]["items"])
    if done:
        assert done.returncode == (1 if m["alerts"] else 0)
        assert desk.as_of in done.stdout and "Traceback" not in done.stderr
        assert all(a["check"] in done.stdout for a in m["alerts"])


# --- small books ---------------------------------------------------------------------------------------------------


def tiny(last, due, out):
    """Eight loans last paid on `last`, and one loan per date in `due` whose instalment of that date is unpaid."""
    b, rows = s.TinyBook(), [(last, True)] * 8 + [(d, False) for d in due]
    for i, (when, paid) in enumerate(rows):
        lid = f"L{90000 + i}"
        b.t["loans"].append([lid, f"B{90000 + i}", "sme", "D01", "term", s.iso(when - 180 * DAY), 9000.0, "ETB", 1, 8])
        for no in range(1, 9):
            d = when + (no - 6) * 30 * DAY
            b.t["schedule"].append([lid, no, s.iso(d), 1000.0])
            if no < 6 or (no == 6 and paid):
                b.t["payments"].append([lid, no, s.iso(d), s.iso(d), 1000.0])
    return b.write(out)


@pytest.fixture(scope="module")
def small(desk, run_cli):
    """GET /monitoring after two very small books were scored, the second as the newest list."""
    desk.look("stable")
    r1, r2 = AS_OF - 60 * DAY, AS_OF - 7 * DAY
    s.ok(run_cli("import", "--data", tiny(r1, [r1 + 2 * DAY] * 4 + [r1 + 9 * DAY], desk.data / "tiny1"), env=desk.env))
    for days in (8, 10):
        s.ok(run_cli("weekly", "--as-of", s.iso(r1 + days * DAY), env=desk.env))
    s.ok(run_cli("import", "--data", tiny(r2, [r2 + 2 * DAY] * 6, desk.data / "tiny2"), env=desk.env))
    s.ok(run_cli("weekly", "--as-of", desk.as_of, env=desk.env))
    return desk.monitoring("small"), r1


def test_small_books_are_not_measured(small):
    """MLO-03, contract: under 120 scored loans there is no verdict and no alert, and the note says why."""
    m = small[0]
    assert status(m) == {"inputs": "not_measured", "scores": "not_measured", "freshness": "ok", "accuracy": "not_measured", "model": "ok"}
    assert all(m[c]["note"] for c in ("inputs", "scores", "accuracy")) and m["alerts"] == []
    assert m["inputs"]["loans"] == m["scores"]["loans"] == 14
    assert m["freshness"]["days_behind"] == 7, "seven days is not over seven, though six instalments fell due"


def test_freshness_needs_both_a_gap_and_instalments_due(small):
    """MLO-03, contract: eight days with four instalments due is quiet; ten days with five is an alert."""
    found = {h["as_of"]: h["alerts"] for h in small[0]["history"]}
    assert [found[s.iso(small[1] + d * DAY)] for d in (8, 10)] == [0, 1]


def test_no_loan_or_borrower_id(desk, small):
    """MLO-03, SEC-06, contract: totals only, also in what the command prints."""
    text = json.dumps(desk.seen) + "".join(d.stdout + d.stderr for d in desk.printed.values())
    assert re.findall(r"\b[LB]\d{5}\b", text) == []
