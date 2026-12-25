"""E-LEAK-01 and E-COV-01 at small scale, against values worked out by hand.

Scoring date T is Monday 29 July 2024. Instalments fall due on the 1st, so 1 to 7 are due and an unpaid July
instalment is 28 days late.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from .support import OFFICER_DISTRICTS, T, TinyBook, ok, read_scores, score

CLEARED = "2024-06-01"

# Loans in clear decline: some must be flagged by any sensible rules score. Values worked out by hand.
BAD = {
    # May 24 late, June 27 late, July unpaid; each of the three also part-paid on its due date
    "BAD1": {"avg_days_late_last3": 79 / 3, "avg_days_late_prev3": 0, "lateness_change": 79 / 3, "max_days_late_last6": 28,
             "split_count_last6": 3, "days_past_due": 28},
    "BAD2": {"avg_days_late_last3": 73 / 3, "avg_days_late_prev3": 0, "lateness_change": 73 / 3, "max_days_late_last6": 28,
             "split_count_last6": 0, "days_past_due": 28},
    # June recorded two weeks after payment (counts from the payment date); July paid but not yet recorded
    "BAD3": {"avg_days_late_last3": 25, "avg_days_late_prev3": 3, "lateness_change": 22, "max_days_late_last6": 28,
             "split_count_last6": 0, "days_past_due": 28},
    # June overpaid in three parts, the first of them recorded only in August: by T it was full on 26 June
    "BAD4": {"avg_days_late_last3": 79 / 3, "avg_days_late_prev3": 0, "lateness_change": 79 / 3, "max_days_late_last6": 28,
             "split_count_last6": 1, "days_past_due": 28},
}
SCORED = {"GOOD", "LATEREC", "LATEREC_TWIN", "PART80", "TOLIN", "TOLOUT", "OVERPAID", "OVERPAID_TWIN", "DPD29", "HIST3", "TAIL",
          "EVENT_LATER", *BAD}
INSUFFICIENT = {"HIST2", "HIST0"}
NO_ROW = {"DPD30", "OLDPART", "NOT_YET", "REPAID", "EVENT_TODAY", "EVENT_PAST"}


def tiny_book() -> TinyBook:
    b, july = TinyBook(), "2024-07-01"
    b.loan("GOOD").loan("LATEREC", pay={7: [("2024-07-03", "2024-08-05", 1000.0)]}).loan("LATEREC_TWIN", pay={7: []})
    b.loan("PART80", pay={7: [(july, july, 800.0)]})
    b.loan("TOLIN", pay={7: [(july, july, 999.0)]}).loan("TOLOUT", pay={7: [(july, july, 998.5)]})
    early = [("2024-07-05", "2024-07-05", 600.0), ("2024-07-09", "2024-07-09", 600.0)]
    b.loan("OVERPAID", pay={7: [("2024-07-02", "2024-08-20", 600.0), *early]}).loan("OVERPAID_TWIN", pay={7: early})
    b.loan("DPD29", first="2024-01-30", pay={6: []}).loan("DPD30", first="2024-01-29", pay={6: []})
    b.loan("OLDPART", pay={3: [("2024-03-01", "2024-03-01", 800.0)]})
    b.loan("HIST3", first="2024-05-29").loan("HIST2", first=CLEARED).loan("HIST0", first="2024-08-20")
    b.loan("NOT_YET", first="2024-10-01")
    b.loan("REPAID", first="2023-06-01").loan("TAIL", first="2023-08-01", pay={12: []})
    b.loan("EVENT_TODAY").loan("EVENT_PAST").loan("EVENT_LATER")
    b.t["events"] += [["EVENT_TODAY", "restructured", T], ["EVENT_PAST", "written_off", "2024-02-10"],
                      ["EVENT_LATER", "restructured", "2024-07-30"]]
    b.t["watchlist"] += [["EVENT_PAST", "2024-02-01"], ["PART80", "2024-07-31"]]
    may, june = "2024-05-01", "2024-06-01"
    b.loan("BAD1", pay={5: [(may, may, 400.0), ("2024-05-25", "2024-05-25", 600.0)],
                        6: [(june, june, 400.0), ("2024-06-28", "2024-06-28", 600.0)], 7: [(july, july, 400.0)]})
    b.loan("BAD2", late={5: 20, 6: 25}, pay={7: []})
    b.loan("BAD3", late={2: 3, 4: 6, 5: 22}, pay={6: [("2024-06-26", "2024-07-10", 1000.0)], 7: [("2024-07-02", "2024-08-09", 1000.0)]})
    b.loan("BAD4", late={5: 26}, pay={6: [("2024-06-05", "2024-08-20", 600.0), ("2024-06-12", "2024-06-12", 600.0),
                                          ("2024-06-26", "2024-06-26", 600.0)], 7: []})
    return b


@pytest.fixture(scope="module")
def tiny(tmp_path_factory):
    return tiny_book().write(tmp_path_factory.mktemp("tiny") / "data")


@pytest.fixture(scope="module")
def bank_book(tiny):
    return tiny, T, 1


@pytest.fixture(scope="module")
def rows(run_cli, tiny, rules_model, tmp_path_factory):
    d = score(run_cli, tiny, rules_model, tmp_path_factory.mktemp("s") / "s.csv")
    assert list(d.columns) == ["loan_id", "as_of", "status", "score", "flagged", "evidence"]
    assert not d.duplicated(["loan_id", "as_of"]).any()
    return d.set_index("loan_id")


def test_one_row_per_eligible_loan(rows):
    """RSK-01, RSK-05, E-COV-01: under 30 days past due, disbursed, active and no earlier problem event."""
    assert set(rows.index[rows.status == "scored"]) == SCORED
    assert set(rows.index[rows.status == "insufficient_history"]) == INSUFFICIENT
    assert not NO_ROW & set(rows.index)
    assert set(rows.as_of) == {T}


def test_insufficient_history_is_never_low_risk(rows):
    """RSK-05: fewer than three instalments due gives a status, score 0, no flag and no evidence."""
    r = rows.loc[sorted(INSUFFICIENT)]
    assert (r.score == 0).all() and (r.flagged == 0).all() and (r.evidence == "[]").all()


def test_scores_and_evidence_are_well_formed(rows):
    """RSK-02, EXP-01: scores lie in 0..1; evidence appears exactly on flagged rows."""
    assert rows.score.between(0, 1).all() and rows.flagged.isin([0, 1]).all()
    assert ((rows.evidence != "[]") == (rows.flagged == 1)).all()


def test_flag_follows_one_threshold(rows):
    """RSK-06: `flagged` is a threshold on the score."""
    r = rows[rows.status == "scored"]
    if r.flagged.nunique() == 2:
        assert r.score[r.flagged == 1].min() > r.score[r.flagged == 0].max()


def test_late_recorded_payment_is_invisible(rows):
    """RSK-03, E-LEAK-01: a payment recorded after T scores the same as no payment at all."""
    assert rows.score["LATEREC"] == rows.score["LATEREC_TWIN"]
    assert rows.score["OVERPAID"] == rows.score["OVERPAID_TWIN"]


def test_evidence_equals_hand_computed_values(rows):
    """EXP-02, RSK-03: each quoted metric equals the value worked out by hand from the records known at T."""
    flagged = [x for x in BAD if rows.flagged[x] == 1]
    assert flagged, "loans going from punctual to four weeks late must be flagged, or this test checks nothing"
    for lid in flagged:
        for e in json.loads(rows.evidence[lid]):
            assert set(e) == {"metric", "value"}
            assert e["value"] == pytest.approx(BAD[lid][e["metric"]], abs=0.006), (lid, e)


TIMELINE = {  # instalment: (state, paid_in_full_at, amount_paid, days_late)
    "LATEREC": {6: ("paid", "2024-06-01", 1000, 0), 7: ("unpaid", None, 0, 28)},
    "PART80": {7: ("part_paid", None, 800, 28)},
    "TOLIN": {7: ("paid", "2024-07-01", 999, 0)},
    "TOLOUT": {7: ("part_paid", None, 998.5, 28)},
    "OVERPAID": {7: ("paid", "2024-07-09", 1200, 8)},
    "BAD3": {6: ("paid", "2024-06-26", 1000, 25), 7: ("unpaid", None, 0, 28)},
    "BAD4": {6: ("paid", "2024-06-26", 1200, 25)},
}


@pytest.mark.parametrize("lid", TIMELINE)
def test_timeline_shows_only_what_was_recorded(bank, lid):
    """RSK-03, REV-03: late-recorded, partial, near-full and out-of-order overpaid instalments, by hand."""
    assert "D01" in OFFICER_DISTRICTS
    t = {x["instalment_no"]: x for x in bank.get("officer", f"/loans/{lid}")["timeline"]}
    assert len(t) == 12
    assert {t[n]["state"] for n in range(8, 13)} == {"upcoming"}
    for no, want in TIMELINE[lid].items():
        assert (t[no]["state"], t[no]["paid_in_full_at"], t[no]["amount_paid"], t[no]["days_late"]) == want


def test_future_records_change_nothing_tiny(run_cli, tiny, rules_model, tmp_path, rows):
    """RSK-03, E-LEAK-01: deleting everything recorded after T leaves every row identical."""
    from run_evals import truncate

    truncate(tiny, tmp_path / "cut", T)
    cut = score(run_cli, tmp_path / "cut", rules_model, tmp_path / "c.csv").set_index("loan_id")
    pd.testing.assert_frame_equal(cut.sort_index(), rows.sort_index())


def test_future_records_change_nothing_book(run_cli, book_dir, rules_model, rules_backtest, tmp_path):
    """RSK-03, E-LEAK-01: as above on the 300-loan book over eight months, all columns."""
    from run_evals import S, truncate

    truncate(book_dir, tmp_path / "cut", "2024-08-26")
    ok(run_cli("backtest", "--data", tmp_path / "cut", "--from", S, "--to", "2024-08-26", "--model", rules_model, "--out", tmp_path / "c.csv"))
    key = ["as_of", "loan_id"]
    full = read_scores(rules_backtest)
    full = full[full.as_of <= "2024-08-26"].sort_values(key).reset_index(drop=True)
    pd.testing.assert_frame_equal(read_scores(tmp_path / "c.csv").sort_values(key).reset_index(drop=True), full)


def test_backtest_covers_every_eligible_loan_each_week(book_dir, rules_backtest):
    """RSK-01, RSK-05, E-COV-01: every seventh day from --from; rows equal the eligible loans, no more and no fewer."""
    from common import Book
    from run_evals import E, S, o

    p, book = read_scores(rules_backtest), Book(book_dir)
    weeks = [str(d.date()) for d in pd.date_range(S, E, freq="7D")]
    assert sorted(p.as_of.unique()) == weeks
    for d in weeks[::8]:
        f, got = book.facts(o(d)), p[p.as_of == d]
        assert sorted(got.loan_id) == sorted(book.ids[f.eligible])
        few = f.eligible & (f.instalments_due < 3)
        assert sorted(got.loan_id[got.status == "insufficient_history"]) == sorted(book.ids[few])


def test_backtest_and_score_agree(run_cli, book_dir, rules_model, rules_backtest, tmp_path):
    """MLO-02, RSK-01: `score` on one date gives the same rows as `backtest` on that date."""
    d = "2024-06-24"
    one = score(run_cli, book_dir, rules_model, tmp_path / "s.csv", d).sort_values("loan_id")
    p = read_scores(rules_backtest)
    p = p[p.as_of == d].sort_values("loan_id")
    assert list(one.loan_id) == list(p.loan_id) and len(p)
    assert np.allclose(one.score, p.score, atol=1e-9)
    assert list(one.flagged) == list(p.flagged) and list(one.evidence) == list(p.evidence)
