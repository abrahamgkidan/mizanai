"""E-REV-01 at the API: weekly list, filters, loan page and append-only decisions."""

from __future__ import annotations

import pandas as pd
import pytest
import sqlalchemy as sa

from .support import ok, score, visible

LEAD = "risk_lead"


@pytest.fixture(scope="module")
def items(bank):
    items = bank.get(LEAD, "/worklist")["items"]
    assert len(items) >= 4, "the review book holds 12 loans in steep decline; too few flagged to test the list"
    return items


def decide(bank, loan, decision, note="", who=LEAD, **extra):
    r = bank.call(who, "POST", f"/loans/{loan}/decisions", json={"decision": decision, "note": note, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_worklist_is_ranked_and_complete(bank, items, run_cli, rules_model, tmp_path):
    """REV-01, RSK-05: every flagged loan, highest score first; loans too new to score are listed apart."""
    w = bank.get(LEAD, "/worklist")
    d = score(run_cli, bank.data, rules_model, tmp_path / "s.csv", bank.as_of).set_index("loan_id")
    assert w["as_of"] == bank.as_of
    assert {i["loan_id"] for i in items} == set(d.index[d.flagged == 1])
    assert w["total_flagged"] == len(items)
    assert [i["rank"] for i in items] == list(range(1, len(items) + 1))
    assert [i["score"] for i in items] == sorted((i["score"] for i in items), reverse=True)
    assert all(i["score"] == pytest.approx(d.score[i["loan_id"]], abs=1e-6) for i in items)
    new = w["insufficient_history"]
    assert new["count"] == 3 and {i["loan_id"] for i in new["items"]} == {"NEW0", "NEW1", "NEW2"}


def test_worklist_rows_match_the_loan(bank, items):
    """REV-01: sector, district, product, outstanding, main reason and weeks flagged agree with the loan page."""
    loans = pd.read_csv(bank.data / "loans.csv").set_index("loan_id")
    for i in items:
        page = bank.get(LEAD, f"/loans/{i['loan_id']}")
        for k in ("sector", "district", "product", "currency"):
            assert i[k] == page["loan"][k] == loans.at[i["loan_id"], k]
        assert 0 < i["outstanding"] == page["loan"]["outstanding"] <= 12000
        assert i["main_reason"] in [r["sentence"] for r in page["reasons"]]
        flags = [h["flagged"] for h in sorted(page["score_history"], key=lambda h: h["as_of"])]
        if all(flags):
            assert i["weeks_flagged"] == bank.weeks
        elif not any(flags[:-1]):
            assert i["weeks_flagged"] == 1
        else:
            assert 1 <= i["weeks_flagged"] < bank.weeks


@pytest.mark.parametrize("field", ["district", "sector", "product"])
def test_filters(bank, items, field):
    """REV-02: each filter returns exactly the matching rows and keeps their rank."""
    ids = lambda rows: [(r["rank"], r["loan_id"]) for r in rows]  # noqa: E731
    for value in {i[field] for i in items}:
        got = bank.get(LEAD, "/worklist", **{field: value})["items"]
        assert ids(got) == ids(i for i in items if i[field] == value)
    assert bank.get(LEAD, "/worklist", **{field: "nothing-like-this"})["items"] == []


def test_filters_combine(bank, items):
    """REV-02: filters are joined with AND."""
    want = [i["loan_id"] for i in items if i["district"] == items[0]["district"] and i["sector"] == items[0]["sector"]]
    got = bank.get(LEAD, "/worklist", district=items[0]["district"], sector=items[0]["sector"])["items"]
    assert [i["loan_id"] for i in got] == want


def test_loan_page(bank, items):
    """REV-03: details, reasons, schedule-versus-paid timeline and score history of a flagged loan."""
    for item in items:
        lid = item["loan_id"]
        page = bank.get(LEAD, f"/loans/{lid}")
        assert (page["as_of"], page["status"], page["flagged"]) == (bank.as_of, "scored", True)
        assert page["score"] == item["score"] and page["reasons"]
        assert page["loan"]["borrower_id"] == "B" + lid and page["loan"]["instalment_count"] == 12
        history = {h["as_of"]: h for h in page["score_history"]}
        assert sorted(history) == ["2024-07-15", "2024-07-22", "2024-07-29"]
        assert history[bank.as_of]["score"] == page["score"]
        want = visible(bank.data, lid, bank.as_of)
        assert len(page["timeline"]) == len(want)
        for t in page["timeline"]:
            w = want[t["instalment_no"]]
            keys = [k for k in w if k != "days_late" or w["state"] != "upcoming"]
            assert {k: t[k] for k in keys} == {k: w[k] for k in keys}


def test_loan_page_without_enough_history(bank):
    """RSK-05, REV-03: says so, with no score, rather than showing low risk."""
    page = bank.get(LEAD, "/loans/NEW0")
    assert (page["status"], page["score"], page["flagged"], page["reasons"]) == ("insufficient_history", None, False, [])


def test_unknown_loan_is_404(bank):
    """REV-03, contract."""
    assert bank.call(LEAD, "GET", "/loans/NO_SUCH_LOAN").status_code == 404
    r = bank.call(LEAD, "POST", "/loans/NO_SUCH_LOAN/decisions", json={"decision": "keep_watching", "note": "x"})
    assert r.status_code == 404


def test_decision_is_recorded_with_user_and_time(bank, items):
    """REV-04, REV-02: decision, note, user and time are kept, and the list can be filtered by it."""
    lid = next(i["loan_id"] for i in items if i["district"] == "D01")
    assert lid in {i["loan_id"] for i in bank.get(LEAD, "/worklist", decision_status="none")["items"]}
    note = "Called; ሰላም <b>& \"quotes\"</b>"
    made = decide(bank, lid, "contact_borrower", note, who="officer")
    assert (made["decision"], made["note"], made["user"], made["corrects_id"]) == ("contact_borrower", note, "officer", None)
    age = pd.Timestamp.now(tz="UTC") - pd.to_datetime(made["created_at"], utc=True)
    assert abs(age) < pd.Timedelta(minutes=5)
    assert bank.get("officer", f"/loans/{lid}")["decisions"][0] == made
    assert lid in {i["loan_id"] for i in bank.get(LEAD, "/worklist", decision_status="contact_borrower")["items"]}
    assert lid not in {i["loan_id"] for i in bank.get(LEAD, "/worklist", decision_status="none")["items"]}


def test_correction_adds_an_entry(bank, items):
    """REV-04: a correction is a new entry; the first is unchanged; newest first; the list shows the latest."""
    lid = items[1]["loan_id"]
    first = decide(bank, lid, "not_a_concern", "wrong loan")
    second = decide(bank, lid, "prepare_restructuring", "meant this", corrects_id=first["id"])
    assert second["corrects_id"] == first["id"] and second["id"] != first["id"]
    assert bank.get(LEAD, f"/loans/{lid}")["decisions"][:2] == [second, first]
    status = {i["loan_id"]: i["decision_status"] for i in bank.get(LEAD, "/worklist")["items"]}
    assert status[lid] == "prepare_restructuring"


def test_cannot_correct_another_loans_decision(bank, items):
    """REV-04: `corrects_id` must be a decision on the same loan."""
    a, b = items[2]["loan_id"], items[3]["loan_id"]
    other = decide(bank, a, "keep_watching")
    r = bank.call(LEAD, "POST", f"/loans/{b}/decisions", json={"decision": "keep_watching", "note": "x", "corrects_id": other["id"]})
    assert r.status_code in (404, 409, 422)


def test_unknown_decision_is_refused(bank, items):
    """REV-04, contract: only the four decisions exist."""
    r = bank.call(LEAD, "POST", f"/loans/{items[0]['loan_id']}/decisions", json={"decision": "seize_assets", "note": "x"})
    assert r.status_code == 422


def test_api_offers_no_way_to_change_a_decision(bank, items):
    """REV-04: no update or delete route."""
    lid = items[0]["loan_id"]
    made = decide(bank, lid, "keep_watching")
    for method in ("PUT", "PATCH", "DELETE"):
        for path in (f"/loans/{lid}/decisions", f"/loans/{lid}/decisions/{made['id']}"):
            assert bank.call(LEAD, method, path, headers={"X-Mizan-Request": "1"}).status_code in (404, 405)


@pytest.mark.parametrize("statement", ["UPDATE review_decision SET id = id", "DELETE FROM review_decision"])
def test_database_rejects_changes_to_decisions(bank, items, statement):
    """REV-04: append-only holds even for direct SQL as the database owner."""
    lid = items[0]["loan_id"]
    decide(bank, lid, "keep_watching", "kept")
    before = bank.sql("select to_jsonb(d)::text from review_decision d order by 1")
    assert before
    with pytest.raises(sa.exc.DBAPIError):
        bank.sql(statement)
    assert bank.sql("select to_jsonb(d)::text from review_decision d order by 1") == before


def test_repeating_the_weekly_run_changes_nothing(bank, items, run_cli):
    """MLO-02, REV-01, REV-04: same list, same weeks flagged, decisions kept."""
    lid = items[0]["loan_id"]
    before = bank.get(LEAD, "/worklist"), bank.get(LEAD, f"/loans/{lid}")
    ok(run_cli("weekly", "--as-of", bank.as_of, "--weeks", bank.weeks, env={"MIZAN_DATABASE_URL": bank.db_url}))
    assert (bank.get(LEAD, "/worklist"), bank.get(LEAD, f"/loans/{lid}")) == before
