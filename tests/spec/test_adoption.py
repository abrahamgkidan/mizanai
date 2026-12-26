"""RPT-04, E-HUM-05: the share of flags reviewed and acted on, by month, against the targets DBE has signed.

Lists are made by the product and then moved into the past (see support.py). `report()` checks on every reading that
shares, states and districts agree with the counts.
"""

from __future__ import annotations

import json
from collections import Counter

import pandas as pd
import pytest

from .support import (T, decide_at, ethiopian, forget_lists, iso, make_list, month_of, move_list, ok, queue_and_score,
                      rewrite, utc)

LEAD = "risk_lead"
FLAGGED = [f"BAD{i:02d}" for i in range(12)]  # BADnn is in D01, D02 or D03 for nn % 3 = 0, 1 or 2
AS_OF, MADE = "2024-03-04", "2024-03-05T06:10:00+00:00"  # one ordinary list
PRIOR = "2023-11-27", "2024-02-27T06:10:00+00:00"  # the counted list before it: made 7 days earlier, on records of 98 days earlier
MINUTE, DAY = pd.Timedelta(minutes=1), pd.Timedelta(days=1)
SIGNED = {"reviewed": 0.7, "acted": 0.25, "signed_by": "Test signer", "signed_on": "2024-01-31"}


def district(loan):
    return f"D0{int(loan[3:]) % 3 + 1}"


def report(bank, month=None, who=LEAD):
    """GET /reports/monthly, after checking everything in it that follows from its own counts."""
    r = bank.get(who, "/reports/monthly", **({"month": month} if month else {}))
    if month:
        assert r["month"] == month
    first = pd.Timestamp(r["month"] + "-01")
    assert (r["from"], r["to"]) == (iso(first), iso(first + pd.offsets.MonthEnd(0)))
    for key, days in (("reviewed", 7), ("acted", 14)):
        m = r[key]
        assert (m["days"], m["target"]) == (days, r["targets"][key])
        assert m["status"] == ("not_known" if not m["of"] else "met" if m["done"] / m["of"] >= m["target"] else "below")
        for row, flags in [(m, r["flags"]), *((d[key], d["flags"]) for d in r["districts"])]:
            assert 0 <= row["done"] <= row["of"]
            assert row["of"] + row["waiting"] == flags
            assert row["share"] == (round(row["done"] / row["of"], 4) if row["of"] else None)
        for count in ("done", "of", "waiting"):
            assert sum(d[key][count] for d in r["districts"]) == m[count]
    assert sum(d["flags"] for d in r["districts"]) == r["flags"]
    names = [d["district"] for d in r["districts"]]
    assert len(set(names)) == len(names)
    assert all(month_of(i["made_at"]) == r["month"] for i in r["lists"])
    return r


def by_district(r, key=None):
    """{district: flags}, or how many of them were reviewed or acted on; districts with none left out."""
    return {d["district"]: n for d in r["districts"] if (n := d[key]["done"] if key else d["flags"])}


def count(loans):
    return dict(Counter(map(district, loans)))


def on_screen(bank):
    return [i["loan_id"] for i in bank.get(LEAD, "/worklist")["items"]]


def set_capacity(bank, n):
    assert bank.call(LEAD, "POST", "/capacity", json={"capacity": n}).status_code == 200


def set_targets(bank, **changes):
    return bank.call(LEAD, "POST", "/targets", json={**SIGNED, **changes})


@pytest.fixture(scope="module")
def unsigned(bank):
    """The report of a month with one list, before any test sets targets."""
    forget_lists(bank)
    make_list(bank, AS_OF, MADE)
    return report(bank, "2024-03")


@pytest.fixture(autouse=True)
def clean(bank, unsigned):
    """No runs, lists or decisions, and the default capacity."""
    forget_lists(bank)
    set_capacity(bank, 50)


# --- What a list keeps ------------------------------------------------------------------------------------------


def test_one_list(bank):
    """RPT-04: the flags of the month, the list they came from, and nothing done about them yet."""
    make_list(bank, AS_OF, MADE)
    r = report(bank, "2024-03")
    assert [(i["as_of"], utc(i["made_at"]), i["listed"]) for i in r["lists"]] == [(AS_OF, utc(MADE), 12)]
    assert (r["flags"], by_district(r)) == (12, count(FLAGGED))
    assert [(r[k]["done"], r[k]["of"], r[k]["waiting"]) for k in ("reviewed", "acted")] == [(0, 12, 0)] * 2
    assert r["counted_since"] == "2024-03-05"
    assert report(bank, "2024-03", "auditor") == r


def test_loans_over_the_limit_are_not_flags(bank):
    """RPT-04, REV-05: only the loans within the review limit when the list was made; a later limit changes nothing."""
    set_capacity(bank, 5)
    make_list(bank)
    shown = on_screen(bank)
    assert len(shown) == 5
    r = report(bank)
    assert (r["flags"], r["lists"][0]["listed"], by_district(r)) == (5, 5, count(shown))
    set_capacity(bank, 50)
    assert len(on_screen(bank)) == 12
    assert report(bank) == r


def test_hidden_loans_are_not_flags(bank):
    """RPT-04, REV-06: a loan hidden when the list was made is not on it, and the next one takes its place."""
    make_list(bank, "2024-01-01", "2024-01-02T06:00Z")  # over 90 days earlier, so it does not touch the flags below
    set_capacity(bank, 5)
    hidden = on_screen(bank)[0]
    decide_at(bank, hidden, "not_a_concern")
    make_list(bank)
    shown = on_screen(bank)
    assert len(shown) == 5 and hidden not in shown
    r = report(bank)
    assert (r["flags"], r["lists"][0]["listed"], by_district(r)) == (5, 5, count(shown))


def test_loan_hidden_after_the_list_is_a_reviewed_flag(bank):
    """RPT-04: hiding a loan later does not take its flag away."""
    made = make_list(bank)
    decide_at(bank, "BAD00", "not_a_concern")
    move_list(bank, made, AS_OF, utc("now") - 8 * DAY)
    rewrite(bank, "update review_decision set created_at = now() - interval '7 days'")
    r = report(bank, month_of(utc("now") - 8 * DAY))
    assert (r["flags"], r["reviewed"]["done"], r["reviewed"]["of"]) == (12, 1, 12)


def test_scoring_an_older_date_makes_no_list(bank, run_cli):
    """RPT-04: only a list for the newest date counts; here through the command."""
    env = {"MIZAN_DATABASE_URL": bank.db_url}
    ok(run_cli("weekly", "--as-of", T, env=env))
    before = report(bank)
    assert (before["flags"], [(i["as_of"], i["listed"]) for i in before["lists"]]) == (12, [(T, 12)])
    kept = "select id, run_id, made_at from list_made order by id"
    rows = bank.sql(kept)
    ok(run_cli("weekly", "--as-of", "2024-07-22", env=env))
    queue_and_score(bank, "2024-07-15")
    assert len(bank.sql("select 1 from scoring_run")) == 3
    assert bank.sql(kept) == rows
    assert report(bank) == before


def test_district_is_the_one_of_that_time(bank):
    """RPT-04: a loan that moves to another district later does not take its flag along."""
    make_list(bank, AS_OF, MADE)
    before = report(bank, "2024-03")
    bank.sql("update loan set district = 'D09' where loan_id = 'BAD00'")
    try:
        assert report(bank, "2024-03") == before
    finally:
        bank.sql("update loan set district = 'D01' where loan_id = 'BAD00'")


# --- What one flag is -------------------------------------------------------------------------------------------


def test_many_weeks_are_one_flag(bank):
    """RPT-04: fourteen weekly lists, over 90 days in all, are one flag for each loan, in the first month."""
    weeks = [pd.Timestamp(AS_OF) + 7 * i * DAY for i in range(14)]
    for as_of in weeks:
        make_list(bank, as_of, as_of + 1.25 * DAY)
    assert (weeks[-1] - weeks[0]).days == 91
    flags, dates = {}, []
    for month in ("2024-03", "2024-04", "2024-05", "2024-06"):
        r = report(bank, month)
        flags[month] = r["flags"]
        dates += sorted(i["as_of"] for i in r["lists"])
        assert all(i["listed"] == 12 for i in r["lists"])
    assert flags == {"2024-03": 12, "2024-04": 0, "2024-05": 0, "2024-06": 0}
    assert dates == [iso(d) for d in weeks], "every list is reported once, in its own month"


@pytest.mark.parametrize(
    "gap, made_gap, again",
    [(84, 84, 0), (90, 90, 0), (91, 91, 12), (98, 98, 12), (90, 93, 0), (91, 88, 12)],
)
def test_new_flag_after_90_days_without_one(bank, gap, made_gap, again):
    """RPT-04, SPEC section 5: 90 clear days between two list dates, so 91 from one to the next, as evals/run_evals.py
    counts alerts. The dates of the records decide, not the days on which the lists were made."""
    first = pd.Timestamp("2024-01-08")
    make_list(bank, first, first + 4.25 * DAY)
    make_list(bank, first + gap * DAY, first + (4.25 + made_gap) * DAY)
    assert report(bank, "2024-01")["flags"] == 12
    assert report(bank, month_of(first + (4.25 + made_gap) * DAY))["flags"] == again


def test_the_90_days_run_from_the_last_appearance(bank):
    """RPT-04: loans left off for 98 days are flags again; those that stayed on are not. Each flag needs its own review."""
    start = pd.Timestamp("2024-01-08")
    for days, capacity in ((0, 50), (35, 3), (70, 3), (98, 50)):
        set_capacity(bank, capacity)
        make_list(bank, start + days * DAY, start + (days + 1) * DAY)
        if capacity == 3:
            stayed = on_screen(bank)
    back = [loan for loan in FLAGGED if loan not in stayed]
    decide_at(bank, back[0], "keep_watching", start + 2 * DAY)
    decide_at(bank, back[1], "keep_watching", start + 100 * DAY)
    decide_at(bank, stayed[0], "keep_watching", start + 100 * DAY)
    january, april = report(bank, "2024-01"), report(bank, "2024-04")
    assert (january["flags"], by_district(january, "reviewed")) == (12, count(back[:1]))
    assert (april["flags"], by_district(april), by_district(april, "reviewed")) == (9, count(back), count(back[1:2]))
    assert report(bank, "2024-02")["flags"] == report(bank, "2024-03")["flags"] == 0


# --- Several lists on one day -----------------------------------------------------------------------------------


def two_lists(bank, first, second):
    """Two lists as (capacity, time made). Returns the loans on the shorter one."""
    for i, (capacity, made_at) in enumerate((first, second)):
        set_capacity(bank, capacity)
        make_list(bank, pd.Timestamp(AS_OF) + i * DAY, made_at)
        if capacity < 12:
            short = on_screen(bank)
    return short


def test_flag_starts_at_the_first_listing_of_the_day(bank):
    """RPT-04: the last list of the day counts, and a loan's flag starts when that day first showed it."""
    make_list(bank, *PRIOR)
    before, morning, noon, evening = (utc(f"2024-03-05T{h}:00Z") for h in ("04", "05", "09", "13"))
    early = two_lists(bank, (3, morning), (50, evening))
    late = [loan for loan in FLAGGED if loan not in early]
    decide_at(bank, early[0], "keep_watching", noon)
    decide_at(bank, late[0], "keep_watching", noon)  # before it was listed, but newer than the last list of another day
    decide_at(bank, late[3], "keep_watching", before)  # the same: this morning's list is not the counted list before
    decide_at(bank, early[1], "keep_watching", noon + 7 * DAY)  # too late
    decide_at(bank, late[1], "keep_watching", noon + 7 * DAY)
    decide_at(bank, early[2], "contact_borrower", noon + 14 * DAY)
    decide_at(bank, late[2], "contact_borrower", noon + 14 * DAY)
    r = report(bank, "2024-03")
    assert [(utc(i["made_at"]), i["listed"]) for i in r["lists"]] == [(evening, 12)]
    assert (r["flags"], r["reviewed"]["done"], r["acted"]["done"]) == (12, 4, 1)
    assert by_district(r, "reviewed") == count([early[0], late[0], late[1], late[3]])
    assert by_district(r, "acted") == count([late[2]])


def test_loan_dropped_from_the_last_list_of_the_day_is_no_flag(bank):
    """RPT-04: without a decision, an earlier list of the same day leaves no trace; a loan only on that one is a flag
    when next listed."""
    kept = two_lists(bank, (50, "2024-03-05T05:00Z"), (3, "2024-03-05T13:00Z"))
    r = report(bank, "2024-03")
    assert (r["flags"], [i["listed"] for i in r["lists"]], by_district(r)) == (3, [3], count(kept))
    set_capacity(bank, 50)
    make_list(bank, "2024-04-01", "2024-04-02T06:00Z")
    assert report(bank, "2024-03") == r
    assert report(bank, "2024-04")["flags"] == 9


def test_loan_reviewed_between_two_lists_of_a_day_stays_a_flag(bank):
    """RPT-04: a decision before the day's last list keeps a loan of an earlier one, whatever took it off; a later
    decision does not. Such a loan was shown, so the next list does not make it a flag again."""
    make_list(bank, AS_OF, "2024-03-05T05:00Z")
    shown = on_screen(bank)
    hidden, acted, late = shown[0], shown[-1], shown[-2]
    review = decide_at(bank, hidden, "not_a_concern")  # now, so that it is hidden from the next list
    decide_at(bank, acted, "contact_borrower", "2024-03-05T12:59Z")
    set_capacity(bank, 3)
    make_list(bank, "2024-03-05", "2024-03-05T13:00Z")
    kept = on_screen(bank)
    assert len(kept) == 3 and not {hidden, acted, late} & set(kept)
    rewrite(bank, "update review_decision set created_at = '2024-03-05T09:00Z' where id = :i", i=review)
    decide_at(bank, late, "contact_borrower", "2024-03-05T13:01Z")
    r = report(bank, "2024-03")
    assert (r["flags"], by_district(r), len(r["lists"])) == (5, count([*kept, hidden, acted]), 1)
    assert by_district(r, "reviewed") == count([hidden, acted])
    assert by_district(r, "acted") == count([acted])

    set_capacity(bank, 50)
    make_list(bank, "2024-03-11", "2024-03-12T06:00Z")
    r = report(bank, "2024-03")
    assert (r["flags"], by_district(r)) == (12, count(FLAGGED))
    assert by_district(r, "reviewed") == count([hidden, acted, late]), "the late decision is newer than the list before"
    assert by_district(r, "acted") == count([acted, late])


@pytest.mark.parametrize(
    "first, second, listed",
    [
        ("2024-03-05T20:59Z", "2024-03-05T21:00Z", [12, 3]),  # 23:59 and 00:00 in Addis Ababa
        ("2024-03-05T21:00Z", "2024-03-06T20:59Z", [3]),  # one Ethiopian day over two days in UTC
    ],
)
def test_a_day_is_an_ethiopian_day(bank, first, second, listed):
    """RPT-04, contract: days are those of Ethiopia, three hours ahead of UTC."""
    two_lists(bank, (50, first), (3, second))
    r = report(bank, "2024-03")
    assert sorted((i["listed"] for i in r["lists"]), reverse=True) == listed
    assert (r["flags"], r["counted_since"]) == (listed[0], iso(ethiopian(first).date()))


# --- Months -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "made_at, month, day",
    [("2024-02-29T20:59:59Z", "2024-02", "2024-02-29"), ("2024-02-29T21:00:00Z", "2024-03", "2024-03-01")],
)
def test_month_boundary(bank, made_at, month, day):
    """RPT-04: a flag belongs to the Ethiopian month in which it was shown, whatever the date of the records."""
    make_list(bank, "2024-02-26", made_at)
    got = {m: (r["flags"], len(r["lists"])) for m in ("2024-02", "2024-03") for r in [report(bank, m)]}
    assert got == {m: (12, 1) if m == month else (0, 0) for m in got}
    r = report(bank, month)
    assert (r["counted_since"], r["months"][-1]) == (day, month)


def test_decision_in_the_next_month_counts_for_the_flags_month(bank):
    """RPT-04: the month is the flag's, not the decision's."""
    make_list(bank, "2024-03-25", "2024-03-30T06:00Z")
    decide_at(bank, "BAD00", "contact_borrower", "2024-04-04T06:00Z")
    march, april = report(bank, "2024-03"), report(bank, "2024-04")
    assert [march[k]["done"] for k in ("reviewed", "acted")] == [1, 1]
    assert (april["flags"], april["reviewed"]["of"], april["reviewed"]["share"]) == (0, 0, None)


def test_months_run_from_the_first_list_to_now(bank):
    """RPT-04, contract: every month, newest first, with or without a list; the current one when none is named."""
    make_list(bank, AS_OF, MADE)
    now = month_of("now")
    r = report(bank)
    assert r["month"] == now
    assert r["months"] == [str(p) for p in pd.period_range("2024-03", now, freq="M")][::-1]
    assert (r["flags"], r["lists"], r["counted_since"]) == (0, [], "2024-03-05")
    assert report(bank, "2024-03")["months"] == r["months"]


def test_nothing_before_the_first_counted_list(bank):
    """RPT-04: no list, no figures; and a month before the first list stays empty."""
    r = report(bank)
    assert (r["counted_since"], r["lists"], r["flags"], r["districts"]) == (None, [], 0, [])
    assert [r[k]["status"] for k in ("reviewed", "acted")] == ["not_known"] * 2
    make_list(bank, AS_OF, MADE)
    r = report(bank, "2024-02")
    assert (r["counted_since"], r["lists"], r["flags"]) == ("2024-03-05", [], 0)


def test_bad_months_are_refused(bank):
    """RPT-04, contract: 422 for a month in the future, or for something that is no month."""
    future = str(ethiopian("now").tz_localize(None).to_period("M") + 1)
    for month in (future, "2999-01", "2024-13", "2024-00", "march"):
        assert bank.call(LEAD, "GET", "/reports/monthly", params={"month": month}).status_code == 422, month


# --- Reviewed and acted on --------------------------------------------------------------------------------------


def check_done(bank, reviewed, acted):
    r = report(bank, "2024-03")
    assert (r["flags"], r["reviewed"]["of"], r["acted"]["of"]) == (12, 12, 12)
    assert (r["reviewed"]["done"], by_district(r, "reviewed")) == (len(reviewed), count(reviewed))
    assert (r["acted"]["done"], by_district(r, "acted")) == (len(acted), count(acted))


@pytest.mark.parametrize("decision", ["keep_watching", "not_a_concern", "contact_borrower", "prepare_restructuring"])
@pytest.mark.parametrize(
    "after, reviewed, acted",
    [
        (MINUTE, True, True),
        (7 * DAY - MINUTE, True, True),
        (7 * DAY + MINUTE, False, True),
        (14 * DAY - MINUTE, False, True),
        (14 * DAY + MINUTE, False, False),
    ],
    ids=["at once", "in 7 days", "over 7 days", "in 14 days", "over 14 days"],
)
def test_time_limits(bank, decision, after, reviewed, acted):
    """RPT-04, EVALS section 6: any decision within 7 days is a review; two kinds are an action, within 14 days."""
    make_list(bank, AS_OF, MADE)
    decide_at(bank, "BAD04", decision, utc(MADE) + after)
    acts = decision in ("contact_borrower", "prepare_restructuring")
    check_done(bank, ["BAD04"] if reviewed else [], ["BAD04"] if acted and acts else [])


def test_a_flag_counts_once_however_many_decisions(bank):
    """RPT-04: several decisions on a loan are one review; a decision on a loan without a flag is none."""
    make_list(bank, AS_OF, MADE)
    for loan, decision, days in (
        ("BAD00", "contact_borrower", 1), ("BAD00", "contact_borrower", 2), ("BAD00", "prepare_restructuring", 3),
        ("BAD01", "keep_watching", 1), ("BAD01", "contact_borrower", 10),
        ("BAD02", "contact_borrower", 2), ("BAD02", "not_a_concern", 3),  # a new decision takes no action back
        ("GOOD0", "contact_borrower", 1),
    ):  # fmt: skip
        decide_at(bank, loan, decision, utc(MADE) + days * DAY)
    check_done(bank, ["BAD00", "BAD01", "BAD02"], ["BAD00", "BAD01", "BAD02"])


KEEP, CONTACT, PREPARE, NONE = "keep_watching", "contact_borrower", "prepare_restructuring", "not_a_concern"


@pytest.mark.parametrize(
    "entries, reviewed, acted",
    [
        # (decision, days after the flag, index of the entry it corrects)
        ([(KEEP, 1, None), (CONTACT, 20, 0)], True, True),
        ([(CONTACT, 1, None), (KEEP, 2, 0)], True, False),
        ([(CONTACT, 1, None), (KEEP, 20, 0)], True, False),
        ([(CONTACT, 1, None), (KEEP, 2, 0), (PREPARE, 3, 1)], True, True),
        ([(PREPARE, 1, None), (CONTACT, 2, 0), (NONE, 3, 1)], True, False),
        ([(CONTACT, 1, None), (PREPARE, 2, 0), (KEEP, 3, 0)], True, False),
        ([(KEEP, 1, None), (NONE, 2, 0), (CONTACT, 3, 0)], True, True),
        ([(KEEP, 8, None), (CONTACT, 9, 0)], False, True),
        ([(KEEP, 15, None), (CONTACT, 16, 0)], False, False),
        ([(CONTACT, 8, None), (KEEP, 9, 0), (CONTACT, 10, None)], False, True),
    ],
    ids=["late correction to action", "action taken back", "action taken back late", "correction corrected",
         "correction corrected to none", "corrected twice", "corrected twice to action", "after 7 days",
         "after 14 days", "then a new decision"],
)  # fmt: skip
def test_corrections(bank, entries, reviewed, acted):
    """RPT-04, REV-04: the last correction says what was decided, the first entry when."""
    make_list(bank, AS_OF, MADE)
    ids = []
    for decision, days, corrects in entries:
        ids.append(decide_at(bank, "BAD05", decision, utc(MADE) + days * DAY, None if corrects is None else ids[corrects]))
    check_done(bank, ["BAD05"] if reviewed else [], ["BAD05"] if acted else [])


@pytest.mark.parametrize(
    "entries, reviewed, acted",
    [
        # (decision, time after the flag, index of the entry it corrects); the counted list before is 7 days older
        ([(CONTACT, -MINUTE, None)], True, True),
        ([(KEEP, -MINUTE, None)], True, False),
        ([(CONTACT, MINUTE - 7 * DAY, None)], True, True),
        ([(CONTACT, -MINUTE - 7 * DAY, None)], False, False),
        ([(CONTACT, -DAY, None), (KEEP, DAY, 0)], True, False),
        ([(CONTACT, -8 * DAY, None), (CONTACT, DAY, 0)], False, False),
    ],
    ids=["just before", "no action", "just after the list before", "older than the list before", "corrected after the flag",
         "older, corrected after the flag"],
)  # fmt: skip
def test_decision_before_the_flag(bank, entries, reviewed, acted):
    """RPT-04: it counts if it is newer than the counted list before the flag; a correction does not make it newer."""
    make_list(bank, *PRIOR)
    make_list(bank, AS_OF, MADE)
    ids = []
    for decision, after, corrects in entries:
        ids.append(decide_at(bank, "BAD05", decision, utc(MADE) + after, None if corrects is None else ids[corrects]))
    check_done(bank, ["BAD05"] if reviewed else [], ["BAD05"] if acted else [])


@pytest.mark.parametrize(
    "age, reviewed_known, acted_known",
    [
        (7 * DAY - MINUTE, False, False),
        (7 * DAY + MINUTE, True, False),
        (14 * DAY - MINUTE, True, False),
        (14 * DAY + MINUTE, True, True),
    ],
    ids=["under 7 days", "over 7 days", "under 14 days", "over 14 days"],
)
def test_flags_wait_until_their_days_have_passed(bank, age, reviewed_known, acted_known):
    """RPT-04: a flag counts in `of` once its days are over, also when it was reviewed or acted on before that."""
    start = utc("now") - age
    make_list(bank, AS_OF, start)
    decide_at(bank, "BAD00", "contact_borrower", start + DAY)
    r = report(bank, month_of(start))
    for key, known in (("reviewed", reviewed_known), ("acted", acted_known)):
        assert [r[key][k] for k in ("done", "of", "waiting")] == ([1, 12, 0] if known else [0, 0, 12])
        assert (r[key]["share"], r[key]["status"] == "not_known") == ((0.0833, False) if known else (None, True))


def test_waiting_and_counted_flags_in_one_month(bank):
    """RPT-04: of the flags of one day, those shown first are counted while the others still wait."""
    limit = utc("now") - 7 * DAY
    if month_of(limit - 5 * MINUTE) != month_of(limit + 5 * MINUTE):
        limit = limit - 10 * MINUTE  # only in the first minutes of a month; then both are over
    early = two_lists(bank, (3, limit - 5 * MINUTE), (50, limit + 5 * MINUTE))
    decide_at(bank, early[0], "keep_watching", limit)
    decide_at(bank, next(x for x in FLAGGED if x not in early), "keep_watching", limit + DAY)
    r = report(bank, month_of(limit))
    over = 3 if utc("now") < limit + 7 * DAY + 5 * MINUTE else 12
    assert (r["flags"], r["reviewed"]["of"], r["reviewed"]["waiting"]) == (12, over, 12 - over)
    assert r["reviewed"]["done"] == (1 if over == 3 else 2)


# --- Targets ----------------------------------------------------------------------------------------------------


def target_events(bank):
    return bank.sql("select actor, object, detail from audit_event where action = 'set_targets' order by id")


def notes_on_signing(r):
    return {note for note in r["notes"] if "sign" in note.lower()}


def test_before_anyone_has_signed(unsigned):
    """RPT-04, EVALS section 6: 70% and 25%, and a note that nobody has signed them."""
    assert unsigned["targets"] == {"reviewed": 0.7, "acted": 0.25, "signed_by": None, "signed_on": None, "set_by": None}
    assert notes_on_signing(unsigned)


def test_signed_targets_apply_to_every_month(bank, unsigned):
    """RPT-04, SEC-05: the newest targets count, for past months too; who set them is in the report and the audit log."""
    make_list(bank, AS_OF, MADE)
    for body in (
        {"reviewed": 0.8, "acted": 0.3, "signed_by": "የብድር ስጋት ኃላፊ", "signed_on": "2024-02-01"},
        {"reviewed": 0.65, "acted": 1.0, "signed_by": "x" * 200, "signed_on": "2023-12-31"},
    ):
        before = target_events(bank)
        r = bank.call(LEAD, "POST", "/targets", json=body)
        assert r.status_code == 200, r.text
        assert {k: r.json()[k] for k in body} == body
        for month in ("2024-03", month_of("now")):
            got = report(bank, month)
            assert got["targets"] == {**body, "set_by": LEAD}
            assert not notes_on_signing(unsigned) & set(got["notes"])
        new = target_events(bank)[len(before):]
        assert [e[0] for e in new] == [LEAD]
        text = json.dumps([list(new[0][1:])], ensure_ascii=False)
        assert all(str(v) in text for v in (body["reviewed"], body["acted"], body["signed_by"], body["signed_on"]))


def test_met_at_the_target_and_below_under_it(bank):
    """RPT-04: `met` at exactly the target. Seven of ten reviewed, two of ten acted on."""
    set_capacity(bank, 10)
    make_list(bank, AS_OF, MADE)
    for i, loan in enumerate(on_screen(bank)[:7]):
        decide_at(bank, loan, "contact_borrower" if i < 2 else "keep_watching", utc(MADE) + DAY)
    for reviewed, acted, want in ((0.7, 0.2, ["met", "met"]), (0.71, 0.21, ["below", "below"]), (0.69, 0.25, ["met", "below"])):
        assert set_targets(bank, reviewed=reviewed, acted=acted).status_code == 200
        r = report(bank, "2024-03")
        assert (r["reviewed"]["share"], r["acted"]["share"]) == (0.7, 0.2)
        assert [r["reviewed"]["status"], r["acted"]["status"]] == want


@pytest.mark.parametrize(
    "change",
    [{k: v} for k in ("reviewed", "acted") for v in (0, -0.1, 1.01, 70, None, "most")]
    + [{"signed_by": v} for v in ("", None, "x" * 201)]
    + [{"signed_on": v} for v in ("2999-01-01", "31 January", "2024-02-30", None)]
    + ["reviewed", "acted", "signed_by", "signed_on"],
    ids=lambda c: f"no {c}" if isinstance(c, str) else json.dumps(c)[:40],
)
def test_invalid_targets_change_nothing(bank, change):
    """RPT-04, contract: 422, and neither the targets nor the audit log move."""
    assert set_targets(bank).status_code == 200
    before, log = report(bank)["targets"], target_events(bank)
    body = {k: v for k, v in SIGNED.items() if k != change} if isinstance(change, str) else {**SIGNED, **change}
    assert bank.call(LEAD, "POST", "/targets", json=body).status_code == 422
    assert (report(bank)["targets"], target_events(bank)) == (before, log)


def test_targets_cannot_be_signed_tomorrow(bank):
    """RPT-04, contract: today, in Ethiopia, is the last day accepted."""
    today = ethiopian("now")
    assert set_targets(bank, signed_on=iso(today.date())).status_code == 200
    assert set_targets(bank, signed_on=iso((today + 2 * DAY).date())).status_code == 422


# --- People and the upgrade -------------------------------------------------------------------------------------


def test_no_person_is_named(bank):
    """RPT-04, contract: nobody who decided is named or ranked, and no loan or borrower is either."""
    if "qzreviewer" not in {u["username"] for u in bank.get("admin", "/users")["items"]}:
        bank.add_user("qzreviewer", "officer", ["D01"])
    make_list(bank, AS_OF, MADE)
    decide_at(bank, "BAD00", "contact_borrower", utc(MADE) + DAY, who="qzreviewer")
    r = report(bank, "2024-03")
    assert r["acted"]["done"] == 1
    text = json.dumps(r)
    assert not [w for w in ("qzreviewer", "BAD", "borrower_id", "loan_id") if w in text]


BEFORE_T26 = {
    "app_session": "token_hash user_id created_at last_seen expires_at",
    "import_batch": "id fingerprint status is_current created_at created_by rows_total rows_defective report",
    "job": "id kind payload status error created_at finished_at",
    "loan_score": "run_id loan_id status score flagged outstanding",
    "review_capacity": "id capacity username created_at",
    "review_decision": "id loan_id run_id decision note username created_at corrects_id",
    "scoring_run": "id batch_id model_version_id as_of run_record created_at chosen_at",
}
OTHER_TABLES = set("alembic_version app_user audit_event audit_head backup instalment loan loan_event login_failure "
                   "model_version monitoring payment reason set_aside watchlist_entry".split())  # fmt: skip


def back_to_the_version_before(bank):
    """Take out of the database what `mizan db upgrade` has added since migration 0005, and say it is at 0005."""
    drop = [f'drop table "{t}" cascade' for (t,) in bank.sql("select tablename::text from pg_tables where schemaname = 'public'")
            if t not in OTHER_TABLES | set(BEFORE_T26)]
    drop += [f'alter table "{t}" drop column "{c}" cascade' for t, c in bank.sql(
        "select table_name::text, column_name::text from information_schema.columns where table_schema = 'public'")
        if t in BEFORE_T26 and c not in BEFORE_T26[t].split()]
    drop += [f"drop function {f} cascade" for (f,) in bank.sql(
        "select p.oid::regprocedure::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
        "where n.nspname = 'public' and p.proname <> 'refuse_change'")]
    rewrite(bank, *drop, "update alembic_version set version_num = '0005'")


def test_upgrade_takes_the_list_on_screen_as_already_shown(bank, run_cli):
    """RPT-04, contract: no figures from before the upgrade; the next list counts only loans that were not on screen, with
    the decisions made since that list. Last in this file, because it upgrades the database again."""
    move_list(bank, make_list(bank), "2024-07-22")
    bank.sql("update loan_score set flagged = false where loan_id in ('BAD03', 'BAD04')")
    assert len(on_screen(bank)) == 10
    back_to_the_version_before(bank)
    ok(run_cli("db", "upgrade", env={"MIZAN_DATABASE_URL": bank.db_url}))
    assert len(on_screen(bank)) == 10
    r = report(bank)
    assert (r["counted_since"], r["lists"], r["flags"]) == (None, [], 0)
    new = make_list(bank)
    r = report(bank)
    assert (r["flags"], by_district(r)) == (2, {"D01": 1, "D02": 1})
    assert [(i["as_of"], i["listed"]) for i in r["lists"]] == [(T, 12)]
    assert r["counted_since"] == iso(ethiopian("now").date())

    move_list(bank, bank.sql("select id from list_made where baseline")[0][0], made_at=PRIOR[1])
    move_list(bank, new, made_at=MADE)
    decide_at(bank, "BAD03", "contact_borrower", utc(MADE) - DAY)
    decide_at(bank, "BAD04", "contact_borrower", utc(PRIOR[1]) - MINUTE)
    r = report(bank, "2024-03")
    assert (r["flags"], by_district(r, "reviewed"), by_district(r, "acted")) == (2, {"D01": 1}, {"D01": 1})
