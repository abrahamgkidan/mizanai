"""E-REV-02 at the API: the list is capped at the bank's capacity, and "not a concern" hides a loan for a while."""

from __future__ import annotations

import json

import pandas as pd
import pytest

LEAD = "risk_lead"
# The 12 flagged loans of the review book, highest score first. Neither loan_id nor district order, on purpose.
# BADnn is in D01, D02 or D03 for nn % 3 = 0, 1 or 2; `officer` has D01 and D02, `east` has D03.
ORDER = [f"BAD{n:02d}" for n in (7, 2, 9, 4, 11, 0, 5, 10, 3, 8, 1, 6)]
SCORES = {loan: round(0.90 - 0.03 * i, 2) for i, loan in enumerate(ORDER)}
# Decisions cannot be deleted, so a back-dated one is the loan's newest only if nothing else was ever decided on it.
# These loans are therefore each used by one test only.
OLD_A, OLD_B, OLD_C = "BAD06", "BAD01", "BAD08"


@pytest.fixture(scope="module")
def untouched(bank):
    """The list before any test sets a capacity."""
    bank.add_user("east", "officer", ["D03"])
    return bank.get(LEAD, "/worklist")


@pytest.fixture(autouse=True)
def clean(bank, untouched):
    """Known scores in every run, nothing hidden, capacity 50."""
    for loan, score in SCORES.items():
        bank.sql("update loan_score set score = :s where loan_id = :l", s=score, l=loan)
    bank.sql(
        "insert into review_decision (loan_id, run_id, decision, note, username) "
        "select loan_id, run_id, 'keep_watching', 'clean up', username from (select distinct on (loan_id) * "
        "from review_decision order by loan_id, created_at desc, id desc) d where decision = 'not_a_concern'"
    )
    if worklist(bank).get("capacity", 50) != 50:
        set_capacity(bank, 50)


def worklist(bank, who=LEAD, **filters):
    return bank.get(who, "/worklist", **filters)


def ids(rows):
    return [r["loan_id"] for r in rows]


def set_capacity(bank, n):
    r = bank.call(LEAD, "POST", "/capacity", json={"capacity": n})
    assert (r.status_code, r.json()) == (200, {"capacity": n}), r.text


def decide(bank, loan, decision="not_a_concern", who=LEAD, **extra):
    r = bank.call(who, "POST", f"/loans/{loan}/decisions", json={"decision": decision, "note": "x", **extra})
    assert r.status_code == 201, r.text
    return r.json()


def runs(bank):
    """Ids of the three weekly runs, oldest first."""
    return [r[0] for r in bank.sql("select id from scoring_run order by as_of, id")]


def decided_before(bank, loan, ago="0 days", run=-1):
    """A `not_a_concern` made some time ago, on the run at that index."""
    bank.sql(
        "insert into review_decision (loan_id, run_id, decision, note, username, created_at) "
        "values (:l, :r, 'not_a_concern', 'earlier', 'risk_lead', now() - cast(:ago as interval))",
        l=loan, r=runs(bank)[run], ago=ago,
    )  # fmt: skip


def set_score(bank, loan, run, score):
    bank.sql("update loan_score set score = :s where loan_id = :l and run_id = :r", s=score, l=loan, r=runs(bank)[run])


def is_hidden(bank, loan):
    """Whether the loan is hidden, after checking that the list and the loan page agree."""
    w, page = worklist(bank), bank.get(LEAD, f"/loans/{loan}")
    hidden = {i["loan_id"]: i["hidden_until"] for i in w["hidden"]["items"]}
    assert (loan in hidden) != (loan in ids(w["items"])), "a flagged loan under the cap is either listed or hidden"
    assert w["hidden"]["count"] == len(hidden)
    assert page["hidden_until"] == hidden.get(loan)
    return loan in hidden


# --- Capacity ---------------------------------------------------------------------------------------------------


def test_default_capacity_is_50(untouched):
    """REV-05: 50 until a risk lead changes it; nothing is left off a list of 12."""
    assert (untouched["capacity"], untouched["left_off"], untouched["total_flagged"]) == (50, 0, 12)
    assert len(untouched["items"]) == 12
    assert untouched["hidden"] == {"count": 0, "items": []}


@pytest.mark.parametrize("n", [1, 5, 11, 12, 13])
def test_list_never_exceeds_capacity(bank, n):
    """REV-05, E-REV-02: for every role and all officers together; the highest scores in the bank win."""
    set_capacity(bank, n)
    top = ORDER[:n]
    seen = []
    for who, digits in ((LEAD, "012"), ("auditor", "012"), ("officer", "01"), ("east", "2")):
        mine = [loan for loan in ORDER if str(int(loan[3:]) % 3) in digits]
        listed = [loan for loan in top if loan in mine]
        w = worklist(bank, who)
        assert ids(w["items"]) == listed
        assert [i["rank"] for i in w["items"]] == list(range(1, len(listed) + 1))
        assert (w["capacity"], w["total_flagged"], w["left_off"]) == (n, len(mine), len(mine) - len(listed))
        if who in ("officer", "east"):
            seen += ids(w["items"])
    assert len(seen) == min(n, 12) and set(seen) == set(top)


def test_equal_scores_do_not_break_the_cap(bank):
    """REV-05, E-REV-02: with every score the same, all roles still agree on which loans are listed."""
    bank.sql("update loan_score set score = 0.7 where loan_id like 'BAD%'")
    set_capacity(bank, 5)
    listed = ids(worklist(bank)["items"])
    assert len(listed) == 5
    assert sorted(ids(worklist(bank, "officer")["items"]) + ids(worklist(bank, "east")["items"])) == sorted(listed)


def test_officer_without_districts_learns_nothing(bank):
    """REV-05, REV-06: the counts cover only what the user may see."""
    bank.add_user("no_district", "officer")
    decide(bank, ORDER[0])
    set_capacity(bank, 1)
    w = worklist(bank, "no_district")
    assert (w["items"], w["total_flagged"], w["left_off"]) == ([], 0, 0)
    assert w["hidden"] == {"count": 0, "items": []}


def test_filters_leave_counts_and_ranks_alone(bank):
    """REV-05: a filter narrows the capped list; it does not refill it or change rank, left_off or total_flagged."""
    decide(bank, ORDER[1], "contact_borrower")
    decide(bank, ORDER[2])
    set_capacity(bank, 6)
    everything = worklist(bank)
    assert (len(everything["items"]), everything["total_flagged"], everything["left_off"]) == (6, 12, 5)
    fields = {"district": "D03", "sector": "mining", "product": "term", "decision_status": "contact_borrower"}
    for field, value in fields.items():
        got = worklist(bank, **{field: value})
        assert got["items"] == [i for i in everything["items"] if i[field] == value]
        assert 0 < len(got["items"]) < 6
        assert (got["capacity"], got["total_flagged"], got["left_off"]) == (6, 12, 5)


def test_change_applies_at_once_and_is_audited(bank):
    """REV-05: the next list uses the new number, and the audit log keeps who set each value."""
    for n in (4, 7321):
        set_capacity(bank, n)
        w = worklist(bank)
        assert (w["capacity"], len(w["items"])) == (n, min(n, 12))
    log = sorted(bank.get("auditor", "/audit", limit=100)["items"], key=lambda e: e["id"], reverse=True)
    entries = [e for e in log if e["action"] == "set_capacity"][:2]
    assert [e["actor"] for e in entries] == [LEAD, LEAD]
    for entry, n in zip(entries, (7321, 4), strict=True):
        assert str(n) in json.dumps([entry["object"], entry["detail"]])


def test_limits_of_the_range_are_accepted(bank):
    """REV-05, contract: 1 and 10,000 are valid."""
    for n in (1, 10_000):
        set_capacity(bank, n)
        assert worklist(bank)["capacity"] == n


@pytest.mark.parametrize(
    "body",
    [{"capacity": v} for v in (0, -1, 10_001, 10**30, 2.5, "ten", "", None, True, [5])] + [{}, 5],
    ids=lambda b: json.dumps(b),
)
def test_invalid_capacity_changes_nothing(bank, body):
    """REV-05, contract: anything but a whole number from 1 to 10,000 is 422, with no new value or audit entry."""
    count = lambda: bank.sql("select count(*) from audit_event where action = 'set_capacity'")[0][0]  # noqa: E731
    set_capacity(bank, 3)
    before = count()
    assert before > 0
    assert bank.call(LEAD, "POST", "/capacity", json=body).status_code == 422
    assert (worklist(bank)["capacity"], len(worklist(bank)["items"]), count()) == (3, 3, before)


def test_left_off_loan_can_still_be_opened(bank):
    """REV-05: the cap shortens the list; it does not lock the loan or clear its flag."""
    set_capacity(bank, 1)
    page = bank.get("officer", f"/loans/{ORDER[3]}")
    assert (page["flagged"], page["hidden_until"]) == (True, None)


# --- Hiding -----------------------------------------------------------------------------------------------------


def test_hidden_loan_frees_a_place(bank):
    """REV-05, REV-06, E-REV-02: it leaves everyone's list, the next loan moves up, and the cap still holds."""
    set_capacity(bank, 3)
    assert ids(worklist(bank)["items"]) == ORDER[:3]
    made = decide(bank, ORDER[0], who="officer")
    for who in (LEAD, "auditor"):
        w = worklist(bank, who)
        assert ids(w["items"]) == ORDER[1:4]
        assert [i["rank"] for i in w["items"]] == [1, 2, 3]
        assert (w["total_flagged"], w["left_off"], w["hidden"]["count"]) == (12, 8, 1)
    row = worklist(bank)["hidden"]["items"][0]
    page = bank.get(LEAD, f"/loans/{ORDER[0]}")
    until = row.pop("hidden_until")
    want = {k: page["loan"][k] for k in ("loan_id", "sector", "district", "product", "outstanding", "currency")}
    assert row == {**want, "score": SCORES[ORDER[0]]}
    days = pd.to_datetime(until, utc=True) - pd.to_datetime(made["created_at"], utc=True)
    assert abs(days - pd.Timedelta(days=30)) < pd.Timedelta(seconds=1)

    mine, theirs = worklist(bank, "officer"), worklist(bank, "east")
    assert ids(mine["items"]) == [ORDER[2], ORDER[3]] and ids(theirs["items"]) == [ORDER[1]]
    assert (mine["total_flagged"], mine["left_off"], ids(mine["hidden"]["items"])) == (8, 5, [ORDER[0]])
    assert (theirs["total_flagged"], theirs["left_off"], theirs["hidden"]) == (4, 3, {"count": 0, "items": []})


def test_hidden_loan_page_still_opens(bank):
    """REV-06, REV-03: the page shows the score, reasons, decision and the date the loan comes back."""
    loan = ORDER[0]
    before = bank.get("officer", f"/loans/{loan}")
    assert before["hidden_until"] is None
    made = decide(bank, loan)
    page = bank.get("officer", f"/loans/{loan}")
    assert page["hidden_until"] == worklist(bank)["hidden"]["items"][0]["hidden_until"]
    assert page["decisions"][0] == made
    for k in ("status", "score", "flagged", "reasons", "timeline"):
        assert page[k] == before[k]


def test_loan_that_is_not_flagged_is_not_hidden(bank):
    """REV-06, contract: only flagged loans are hidden, so the counts stay right."""
    decide(bank, "GOOD0")
    w = worklist(bank)
    assert (w["hidden"]["count"], w["total_flagged"], w["left_off"]) == (0, 12, 0)
    assert bank.get(LEAD, "/loans/GOOD0")["hidden_until"] is None


def test_hidden_until_the_last_moment(bank):
    """REV-06, E-REV-02: 29 days and 23 hours after the decision the loan is still hidden, for one more hour."""
    decided_before(bank, OLD_A, "29 days 23 hours")
    assert is_hidden(bank, OLD_A)
    until = pd.to_datetime(bank.get(LEAD, f"/loans/{OLD_A}")["hidden_until"], utc=True)
    assert abs(until - pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=1)) < pd.Timedelta(minutes=2)


def test_returns_after_30_days(bank):
    """REV-06, E-REV-02: a minute past 30 days it is back; its latest decision is still shown."""
    decided_before(bank, OLD_B, "30 days 1 minute")
    assert not is_hidden(bank, OLD_B)
    status = {i["loan_id"]: i["decision_status"] for i in worklist(bank)["items"]}
    assert status[OLD_B] == "not_a_concern"


def test_later_not_a_concern_hides_again(bank):
    """REV-06: once the 30 days are over, a new "not a concern" starts another 30."""
    decided_before(bank, OLD_C, "31 days")
    assert not is_hidden(bank, OLD_C)
    made = decide(bank, OLD_C)
    assert is_hidden(bank, OLD_C)
    until = pd.to_datetime(bank.get(LEAD, f"/loans/{OLD_C}")["hidden_until"], utc=True)
    assert until - pd.to_datetime(made["created_at"], utc=True) > pd.Timedelta(days=29)


@pytest.mark.parametrize(
    "then, now, hidden",
    [
        (0.30, 0.45, False),
        (0.80, 0.95, False),  # 0.95 - 0.80 is 0.1499999999999999 in binary
        (0.55, 0.70, False),  # and so is 0.70 - 0.55
        (0.30, 0.60, False),
        (0.30, 0.449999, True),  # scores have six decimals
        (0.80, 0.949999, True),
        (0.80, 0.60, True),
    ],
)
def test_returns_at_a_rise_of_015(bank, then, now, hidden):
    """REV-06, E-REV-02: back at a rise of exactly 0.15 since the decision, even if no single week rose that much."""
    loan = ORDER[2]
    for run, score in enumerate((then, round((then + now) / 2, 6), now)):
        set_score(bank, loan, run, score)
    decided_before(bank, loan, run=0)
    assert is_hidden(bank, loan) is hidden


def test_rise_is_measured_from_the_latest_decision(bank):
    """REV-06: after a return, a new "not a concern" on the higher score hides the loan again."""
    loan = ORDER[2]
    for run, score in enumerate((0.30, 0.40, 0.50)):
        set_score(bank, loan, run, score)
    decided_before(bank, loan, run=0)
    assert not is_hidden(bank, loan)
    decide(bank, loan)
    assert is_hidden(bank, loan)


@pytest.mark.parametrize("decision", ["keep_watching", "contact_borrower", "prepare_restructuring"])
@pytest.mark.parametrize("correction", [False, True])
def test_other_decisions_unhide_and_never_hide(bank, decision, correction):
    """REV-06, REV-04: a newer decision of another kind, or a correction, brings the loan back at once."""
    loan = ORDER[3]
    decide(bank, loan, decision)
    assert not is_hidden(bank, loan)
    made = decide(bank, loan)
    assert is_hidden(bank, loan)
    decide(bank, loan, decision, **({"corrects_id": made["id"]} if correction else {}))
    assert not is_hidden(bank, loan)
    decide(bank, loan)
    assert is_hidden(bank, loan)


def test_hidden_items_follow_the_filters(bank):
    """REV-06, REV-02: by district, sector and product; total_flagged and left_off do not move."""
    hidden = ORDER[:5]
    for loan in hidden:
        decide(bank, loan)
    everything = worklist(bank)["hidden"]["items"]
    assert sorted(ids(everything)) == sorted(hidden)
    for field in ("district", "sector", "product"):
        for value in {i[field] for i in everything}:
            w = worklist(bank, **{field: value})
            assert sorted(ids(w["hidden"]["items"])) == sorted(i["loan_id"] for i in everything if i[field] == value)
            assert (w["total_flagged"], w["left_off"]) == (12, 0)
        assert worklist(bank, **{field: "nothing-like-this"})["hidden"]["items"] == []


# --- What counts as reviewed -------------------------------------------------------------------------------------


def old_decision(bank, loan, decision, run):
    bank.sql(
        "insert into review_decision (loan_id, run_id, decision, note, username) values (:l, :r, :d, 'x', 'risk_lead')",
        l=loan, r=runs(bank)[run], d=decision,
    )  # fmt: skip


def is_reviewed(bank, loan):
    return next(i["reviewed"] for i in worklist(bank)["items"] if i["loan_id"] == loan)


def test_only_a_decision_on_the_flag_as_it_stands_counts_as_reviewed(bank):
    """Contract, `reviewed`: a decision from before the present run of flags does not answer it."""
    loan = ORDER[4]
    old_decision(bank, loan, "contact_borrower", 0)
    assert is_reviewed(bank, loan)
    bank.sql("update loan_score set flagged = false where loan_id = :l and run_id = :r", l=loan, r=runs(bank)[1])
    try:
        assert not is_reviewed(bank, loan)
        assert next(i for i in worklist(bank)["items"] if i["loan_id"] == loan)["decision_status"] == "contact_borrower"
        decide(bank, loan, "contact_borrower")
        assert is_reviewed(bank, loan)
    finally:
        bank.sql("update loan_score set flagged = true where loan_id = :l and run_id = :r", l=loan, r=runs(bank)[1])


def test_a_dismissed_loan_that_came_back_is_to_be_reviewed_again(bank):
    """REV-06, contract: the rise that brings it back is news, so the old dismissal does not count."""
    loan = ORDER[5]
    old_decision(bank, loan, "not_a_concern", 1)
    set_score(bank, loan, 1, 0.40)
    assert not is_reviewed(bank, loan)


def test_progress_counts_a_loan_dismissed_from_this_list_and_ignores_filters(bank):
    before = worklist(bank)["progress"]
    loan = next(i["loan_id"] for i in worklist(bank)["items"] if not i["reviewed"])
    decide(bank, loan)
    after = worklist(bank)
    assert loan not in ids(after["items"])
    assert after["progress"] == {"reviewed": before["reviewed"] + 1, "of": before["of"]}
    assert worklist(bank, district="nothing-like-this")["progress"] == after["progress"]
