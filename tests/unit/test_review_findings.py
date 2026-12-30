"""One regression test for each fault the independent review confirmed."""

import json

import pandas as pd
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from mizan import db, jobs, review, security
from mizan.api import MAX_IMPORT, create_app
from mizan.asof import Portfolio
from mizan.dates import to_day
from mizan.ingest import CONTRACT, BadInput, read_batch
from mizan.model import Model, save_model
from mizan.reasons import explain
from mizan.source import assert_read_only

DAY = "2025-03-31"
HEAD = {"X-Mizan-Request": "1"}
PASSWORD = "a-long-password-1"  # noqa: S105


def as_known(src, out, day):
    out.mkdir()
    for name, col in {"loans": "disbursed_at", "payments": "recorded_at", "events": "event_date",
                      "watchlist": "entered_at", "schedule": None}.items():  # fmt: skip
        t = pd.read_csv(src / f"{name}.csv", dtype=str)
        (t if col is None else t[t[col] <= day]).to_csv(out / f"{name}.csv", index=False)
    loans, plan = (pd.read_csv(out / f"{n}.csv", dtype=str) for n in ("loans", "schedule"))
    plan[plan.loan_id.isin(loans.loan_id)].to_csv(out / "schedule.csv", index=False)
    return out


def full_report(sha):
    side = {"metrics": {"precision": 0.5, "recall_before_miss": 0.5}, "counts": {}, "ci95": {}}
    period = {"from": "2024-01-01", "to": "2025-03-31", "outcomes_to": "2025-12-31"}
    return {"model_sha256": sha, "period": period, "model": side, "rules": side, "rules_same_alerts": side,
            "segments": {}, "notes": [], "missed_problem_loans": []}  # fmt: skip


def add_model(url, tmp, threshold, note=""):
    save_model(Model("rules", threshold, info={"note": note}), tmp)
    (tmp / "run.json").write_text(json.dumps({"metrics": {}}))
    sha = json.loads((tmp / "model.json").read_text())["sha256"]
    return jobs.register_model(url, tmp, full_report(sha), "test")


@pytest.fixture(scope="module")
def site(db_url, book_dir, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("site")
    data = as_known(book_dir, tmp / "march", DAY)
    late = pd.read_csv(data / "payments.csv", dtype=str)
    lost = late[late.paid_at >= "2025-03-01"].index[:3]
    late.loc[lost, "paid_at"] = ""
    late.to_csv(data / "payments.csv", index=False)
    db.store_batch(db_url, read_batch(data), "test")
    first, second = add_model(db_url, tmp / "m1", 0.42), add_model(db_url, tmp / "m2", 0.05)
    with db.engine(db_url).begin() as c:
        for name in ("risk_lead", "admin"):
            security.create_user(c, name, PASSWORD, name, [], "test")
        jobs.approve_model(c, first, "risk_lead")
    client = TestClient(create_app(db_url), base_url="https://testserver", raise_server_exceptions=False)

    def call(who, method, path, **kw):
        client.cookies.clear()
        if who:
            r = client.post("/api/auth/login", json={"username": who, "password": PASSWORD}, headers=HEAD)
            assert r.status_code == 200
        return client.request(method, f"/api{path}", headers={**HEAD, **kw.pop("headers", {})}, **kw)

    return {"url": db_url, "call": call, "data": data, "first": first, "second": second,
            "lost": set(late.loan_id[lost]), "tmp": tmp}  # fmt: skip


def test_rollback_then_weekly_restores_the_list(site):
    url = site["url"]
    flagged = lambda: site["call"]("risk_lead", "GET", "/worklist").json()["total_flagged"]  # noqa: E731
    jobs.run_weekly(url, DAY)
    before = flagged()
    with db.engine(url).begin() as c:
        jobs.approve_model(c, site["second"], "risk_lead")
    jobs.run_weekly(url, DAY)
    assert flagged() > before
    with db.engine(url).begin() as c:
        jobs.rollback_model(c, site["second"], "risk_lead")
    jobs.run_weekly(url, DAY)
    assert flagged() == before


def test_loans_with_rows_left_out_say_so(site):
    jobs.run_weekly(site["url"], DAY)
    for loan in site["lost"]:
        assert site["call"]("risk_lead", "GET", f"/loans/{loan}").json()["records_set_aside"] >= 1
    for x in site["call"]("risk_lead", "GET", "/worklist").json()["items"]:
        assert (x["records_set_aside"] > 0) == (x["loan_id"] in site["lost"])


@pytest.mark.parametrize("day", ["2062-01-04", "2025-06-30"])
def test_impossible_scoring_dates_are_refused(site, day):
    with pytest.raises(jobs.Conflict):
        jobs.run_weekly(site["url"], day)
    files = {n: open(site["data"] / f"{n}.csv", "rb") for n in CONTRACT}  # noqa: SIM115
    held = len(site["call"]("admin", "GET", "/imports").json()["items"])
    assert site["call"]("admin", "POST", "/imports", files=files, data={"as_of": day}).status_code == 409
    assert len(site["call"]("admin", "GET", "/imports").json()["items"]) == held


def test_upload_is_refused_before_it_is_read(site):
    def body():
        raise AssertionError("the body was read")
        yield b""

    send = lambda who, n: site["call"](who, "POST", "/imports", content=body(), headers={"Content-Length": str(n)})  # noqa: E731
    assert send(None, 1000).status_code == 401
    assert send("risk_lead", 1000).status_code == 403
    assert send("admin", MAX_IMPORT + 1).status_code == 413


def test_job_for_a_replaced_batch_fails(site):
    with pytest.raises(jobs.Conflict, match="replaced"):
        jobs.run_weekly(site["url"], DAY, batch_id=999)


def test_rules_models_from_different_data_are_different(site):
    a, b = (add_model(site["url"], site["tmp"] / n, 0.42, n) for n in ("x", "y"))
    assert a != b


def test_values_the_database_cannot_hold_are_refused(site):
    assert site["call"]("risk_lead", "GET", "/loans/a%00b").status_code in (404, 422)
    body = {"decision": "keep_watching", "note": "x", "corrects_id": 10**30}
    loan = next(iter(site["lost"]))
    assert site["call"]("risk_lead", "POST", f"/loans/{loan}/decisions", json=body).status_code == 422


def test_strict_dates_and_instalment_numbers(site, tmp_path):
    d = as_known(site["data"], tmp_path / "d", DAY)
    p = pd.read_csv(d / "payments.csv", dtype=str)
    p.loc[5, "paid_at"], p.loc[6, "paid_at"], p.loc[7, "paid_at"] = "2021", "2022-01", "2022-01-05T10:00:00+03:00"
    p.to_csv(d / "payments.csv", index=False)
    s = pd.read_csv(d / "schedule.csv", dtype=str)
    pd.concat([s, s.iloc[[0]].assign(instalment_no="01")]).to_csv(d / "schedule.csv", index=False)
    b = read_batch(d)
    assert b.report["other_defects"]["INVALID_VALUE"] == 3
    assert b.report["other_defects"]["DUPLICATE_KEY"] == 1
    Portfolio(b.tables)


def test_wording_fits_short_and_part_paid_histories(book_dir):
    book, rules, seen = Portfolio(read_batch(book_dir).tables), Model("rules", 0.42), set()
    for day in range(to_day("2023-01-02"), to_day("2025-01-06"), 14):
        f = book.facts(day)
        f = f[f.eligible & f.enough_history]
        for (_, row), rs in zip(
            f.iterrows(), explain(f, day, rules.score, lambda i, d=day: book.periods(d, i)), strict=True
        ):
            for r in rs:
                seen.add(r.code)
                assert "last six" not in r.sentence or row.instalments_due >= 6
                assert "unpaid" not in r.sentence
    assert {"LONGEST", "LONGEST_SHORT", "OVERDUE"} <= seen


def test_report_refuses_a_mismatched_back_test(site, run_cli, book_dir, tmp_path):
    def cli(*args):
        return run_cli(*args)

    m, out = site["tmp"] / "m1", tmp_path / "p.csv"
    span = ["--from", "2024-01-01", "--to", "2024-03-04"]
    assert cli("backtest", "--data", book_dir, *span, "--model", m, "--out", out).returncode == 0
    tail = ["--backtest", out, "--data-end", "2025-12-31", "--out", tmp_path / "r"]
    assert cli("report", "--data", book_dir, *span, *tail).returncode == 0
    assert cli("report", "--data", site["data"], *span, *tail).returncode == 2
    assert cli("report", "--data", book_dir, "--from", "2024-02-05", "--to", "2024-03-04", *tail).returncode == 2


def test_report_warns_when_the_period_overlaps_training(book_dir):
    from mizan import report
    from mizan.scoring import score_range

    book = Portfolio(read_batch(book_dir).tables)
    pred = score_range(book, Model("rules", 0.42), to_day("2023-01-02"), to_day("2023-03-06"))
    r = report.build(book, pred, "2023-01-02", "2023-03-06", "2025-12-31", training_cutoff="2023-12-31")
    assert r["notes"][0].startswith("NOT A FAIR TEST")
    with pytest.raises((ValueError, BadInput)):
        report.build(book, pred.assign(loan_id="NOBODY"), "2023-01-02", "2023-03-06", "2025-12-31")


def test_source_role_that_can_switch_to_a_writer_is_refused(db_url):
    e = db.engine(db_url)
    with e.begin() as c:
        for q in ("CREATE TABLE src_t (a int)", "CREATE ROLE rf_writer", "GRANT INSERT ON src_t TO rf_writer",
                  "CREATE ROLE rf_login LOGIN NOINHERIT PASSWORD 'x' IN ROLE rf_writer"):  # fmt: skip
            c.execute(sa.text(q))
    try:
        url = sa.make_url(db_url).set(username="rf_login", password="x").render_as_string(hide_password=False)
        with pytest.raises(PermissionError):
            assert_read_only(url)
        db.engine(url).dispose()
    finally:
        with e.begin() as c:
            for q in ("DROP TABLE src_t", "DROP ROLE rf_login", "DROP ROLE rf_writer"):
                c.execute(sa.text(q))


@pytest.fixture
def scored(site):
    """A flagged loan, and a way to set its score on the runs of three successive weeks."""
    week = [jobs.run_weekly(site["url"], d) for d in ("2025-03-17", "2025-03-24", DAY)]
    loan = site["call"]("risk_lead", "GET", "/worklist").json()["items"][0]["loan_id"]

    def score(*values):
        with db.engine(site["url"]).begin() as c:
            for run, value in zip(week, values, strict=True):
                q = "UPDATE loan_score SET score = :s, flagged = true WHERE run_id = :r AND loan_id = :l"
                assert c.execute(sa.text(q), {"s": value, "r": run, "l": loan}).rowcount == 1

    return loan, week, score


def test_a_loan_that_came_back_for_its_score_stays_back(site, scored):
    loan, week, score = scored
    with db.engine(site["url"]).begin() as c:
        q = ("INSERT INTO review_decision (loan_id, run_id, decision, note, username) "
             "VALUES (:l, :r, 'not_a_concern', '', 'risk_lead')")  # fmt: skip
        c.execute(sa.text(q), {"l": loan, "r": week[0]})
    hidden = lambda: site["call"]("risk_lead", "GET", f"/loans/{loan}").json()["hidden_until"] is not None  # noqa: E731
    listed = lambda: loan in str(site["call"]("risk_lead", "GET", "/worklist").json()["items"])  # noqa: E731
    score(0.50, 0.60, 0.64)
    assert hidden() and not listed()
    score(0.50, 0.66, 0.64)
    assert listed() and not hidden()


def test_a_decision_on_replaced_scores_is_refused(site, scored):
    loan, week, _ = scored
    page = site["call"]("risk_lead", "GET", f"/loans/{loan}").json()
    assert page["run_id"] == week[-1]
    send = lambda run: site["call"]("risk_lead", "POST", f"/loans/{loan}/decisions",  # noqa: E731
                                    json={"decision": "keep_watching", "note": "", "run_id": run})  # fmt: skip
    assert send(week[-2]).status_code == 409
    assert send(week[-1]).status_code == 201
    decisions = site["call"]("risk_lead", "GET", f"/loans/{loan}").json()["decisions"]
    assert len(decisions) == len(page["decisions"]) + 1


def test_the_small_chart_on_the_list_matches_the_loan_page(site, scored):
    def drawn(loan):
        page = site["call"]("risk_lead", "GET", f"/loans/{loan}").json()
        due = [t for t in page["timeline"] if t["due_date"] <= page["as_of"]][-12:]
        return [{"days_late": t["days_late"], "paid": t["state"] == "paid"} for t in due]

    items = site["call"]("risk_lead", "GET", "/worklist").json()["items"]
    assert items
    for x in items:
        assert x["recent"] == drawn(x["loan_id"])
    # The list is short here, so the same figures are checked for more loans than it holds.
    with db.engine(site["url"]).connect() as c:
        run = review.latest_run(c)
        loans = list(
            c.scalars(
                sa.text("SELECT loan_id FROM loan WHERE batch_id = :b ORDER BY loan_id LIMIT 40"), {"b": run.batch_id}
            )
        )
        recent = review._recent(c, run, loans)
    assert all(recent[x] == drawn(x) for x in loans)
    marks = [m for x in recent.values() for m in x]
    assert any(m["paid"] for m in marks) and any(not m["paid"] for m in marks) and any(m["days_late"] for m in marks)
