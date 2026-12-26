"""E-OPS-02: alerts, running failed jobs again and recovery from a crash (OPS-03, OPS-04).

The backup container and restore.sh, and the speed targets of OPS-05, are checked on the installed bundle, not here.
"""

from __future__ import annotations

import itertools
import os
import re
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
import sqlalchemy as sa

from .support import PASSWORDS, Bank, T, ok, register, review_book, upload
from .test_logs import FAIL, IDS, process, wait_for

EARLIER = "2024-07-22"
DUMP = "mizan-20240729T081500Z.dump.enc"
serial = itertools.count()


# --- helpers -------------------------------------------------------------------------------------------------------


def alerts(bank, kind=None):
    """GET /alerts, with the shape the contract fixes and nothing private in it."""
    r = bank.get("admin", "/alerts")
    assert set(r) == {"items"}
    for a in r["items"]:
        assert set(a) == {"kind", "message", "job_id", "since"}
        assert a["kind"] in ("job", "queue", "backup")
        assert a["message"].strip() and "\n" not in a["message"]
        assert not re.search(IDS.pattern + r"|B?EXTRA\d+", a["message"])
        assert not [p for p in PASSWORDS.values() if p in a["message"]]
        assert (a["job_id"] is not None) == (a["kind"] == "job")
        assert a["since"] is not None or a["kind"] == "backup"
        assert a["since"] is None or moment(a["since"]).tzinfo
    return [a for a in r["items"] if kind in (None, a["kind"])]


def moment(text):
    return datetime.fromisoformat(text)


def about(since, expected):
    return abs(moment(since) - expected) < timedelta(seconds=30)


def new_batch(bank, tmp_path, as_of=T):
    """Upload a book never seen before. It becomes current, with scoring queued at `as_of`. Returns the batch id."""
    n = next(serial)
    data = review_book().loan(f"EXTRA{n}").write(tmp_path / f"book{n}")
    r = bank.call("admin", "POST", "/imports", files=upload(data), data={"as_of": as_of})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def work(bank):
    from mizan.jobs import run_pending

    return run_pending(bank.db_url)


@contextmanager
def broken(bank):
    """A table that scoring writes to is away for a while."""
    bank.sql("ALTER TABLE reason RENAME TO reason_gone")
    try:
        yield
    finally:
        bank.sql("ALTER TABLE reason_gone RENAME TO reason")


def newest_job(bank):
    return bank.sql("select max(id) from job")[0][0]


def failed_job(bank, tmp_path, as_of=T):
    """A job of the current batch that really failed. Returns (job id, batch id)."""
    batch = new_batch(bank, tmp_path, as_of)
    with broken(bank):
        work(bank)
    assert scoring(bank, batch)["status"] == "failed"
    return newest_job(bank), batch


def scoring(bank, batch):
    return next(i for i in bank.get("admin", "/imports")["items"] if i["id"] == batch)["scoring"]


def retry(bank, job, who="admin"):
    return bank.call(who, "POST", f"/jobs/{job}/retry")


def runs(bank, batch):
    return bank.sql("select id, as_of::text from scoring_run where batch_id = :b order by id", b=batch)


def age(bank, job, interval):
    """Let time pass for one job, whatever timestamps it has."""
    cols = [c for (c,) in bank.sql(
        "select column_name::text from information_schema.columns where table_schema = 'public' and table_name = 'job' "
        "and data_type like 'timestamp%'")]
    sets = ", ".join(f"{c} = {c} - interval '{interval}'" for c in cols)
    bank.sql(f"update job set {sets} where id = :j", j=job)


def last_event(bank):
    return bank.sql("select max(id) from audit_event")[0][0]


def events(bank, action, after=0):
    return bank.sql(
        "select actor, object || ' ' || detail::text as what from audit_event where action = :a and id > :i order by id",
        a=action, i=after)


def names_job(event, job):
    return re.search(rf"\b{job}\b", event.what)


def backups(bank, *attempts):
    """Replace the recorded backups, oldest first: (hours since it started, error or None, hours it took)."""
    bank.sql("delete from backup")
    for hours, error, *took in attempts:
        start = datetime.now(UTC) - timedelta(hours=hours)
        bank.sql(
            "insert into backup (started_at, finished_at, file, bytes, error) values (:s, :f, :n, :b, :e)",
            s=start, f=start + timedelta(hours=took[0] if took else 0.01), n=None if error else DUMP,
            b=None if error else 12345, e=error)


@pytest.fixture(autouse=True)
def empty_queue(bank):
    """What an earlier test left in the queue is done first."""
    work(bank)


@pytest.fixture
def env(bank):
    return {"MIZAN_DATABASE_URL": bank.db_url}


# --- alerts: failed jobs -------------------------------------------------------------------------------------------


def test_failed_job_alerts_and_a_retry_completes_it(bank, tmp_path):
    """OPS-04, E-OPS-02: a passing fault is alerted, and after it the same job is run again and brings the list."""
    began = datetime.now(UTC)
    batch = new_batch(bank, tmp_path)
    job = newest_job(bank)
    assert alerts(bank, "job") == [], "a job that waits has not failed"
    with broken(bank):
        work(bank)
        [alert] = alerts(bank, "job")
    assert alert["job_id"] == job
    assert T in alert["message"] and scoring(bank, batch)["error"] in alert["message"]
    assert began - timedelta(seconds=30) <= moment(alert["since"]) <= datetime.now(UTC) + timedelta(seconds=30)
    assert runs(bank, batch) == []

    before = last_event(bank)
    r = retry(bank, job)
    assert (r.status_code, r.json()) == (200, {"id": job, "status": "queued"})
    assert scoring(bank, batch)["status"] == "queued"
    assert alerts(bank, "job") == []
    [event] = events(bank, "retry_job", before)
    assert event.actor == "admin" and names_job(event, job)

    assert work(bank) == 1
    assert scoring(bank, batch)["status"] == "done" and not scoring(bank, batch)["error"]
    assert newest_job(bank) == job, "the same job, not a new one"
    assert alerts(bank, "job") == []
    [run] = runs(bank, batch)
    shown = bank.get("risk_lead", "/worklist")
    assert (shown["as_of"], shown["total_flagged"]) == (T, 12)
    assert bank.get("risk_lead", "/loans/BAD00")["run_id"] == run.id
    assert work(bank) == 0
    assert bank.get("auditor", "/audit/check")["ok"]


def test_retry_that_fails_again_alerts_again(bank, tmp_path):
    """OPS-04, E-OPS-02: a retry before the fault is mended is no way to lose the alert, and it can be repeated."""
    job, batch = failed_job(bank, tmp_path)
    assert retry(bank, job).status_code == 200
    with broken(bank):
        work(bank)
    assert [a["job_id"] for a in alerts(bank, "job")] == [job]
    assert retry(bank, job).status_code == 200
    work(bank)
    assert alerts(bank, "job") == [] and len(runs(bank, batch)) == 1


def test_scoring_the_date_another_way_clears_the_alert(bank, run_cli, env, tmp_path):
    """OPS-04, E-OPS-02: another date does not clear it, the same date does; then there is nothing to run again."""
    job, batch = failed_job(bank, tmp_path)
    ok(run_cli("weekly", "--as-of", EARLIER, env=env))
    assert [a["job_id"] for a in alerts(bank, "job")] == [job]
    ok(run_cli("weekly", "--as-of", T, env=env))
    assert alerts(bank, "job") == []
    before = last_event(bank)
    assert retry(bank, job).status_code == 409
    assert events(bank, "retry_job", before) == []
    assert work(bank) == 0
    assert [r.as_of for r in runs(bank, batch)] == [EARLIER, T]


def test_newer_batch_clears_the_alert(bank, tmp_path):
    """OPS-04, E-OPS-02: a failure for a batch that is no longer current does not matter, and is not run again."""
    job, batch = failed_job(bank, tmp_path)
    assert [a["job_id"] for a in alerts(bank, "job")] == [job]
    new_batch(bank, tmp_path)
    assert alerts(bank, "job") == []
    assert retry(bank, job).status_code == 409
    work(bank)
    assert runs(bank, batch) == []


def test_each_failed_job_has_its_own_alert(bank, run_cli, env, tmp_path):
    """OPS-04, contract: one alert for each failed job, and each is cleared by its own date only."""
    job, _ = failed_job(bank, tmp_path)
    [(other,)] = bank.sql(
        "insert into job (kind, payload, status, error, created_at, finished_at) select kind, "
        "replace(payload::text, :t, :e)::jsonb, status, error, created_at, finished_at from job where id = :j returning id",
        t=T, e=EARLIER, j=job)
    found = {a["job_id"]: a["message"] for a in alerts(bank, "job")}
    assert set(found) == {job, other} and len(alerts(bank, "job")) == 2
    assert T in found[job] and EARLIER in found[other]
    ok(run_cli("weekly", "--as-of", T, env=env))
    assert [a["job_id"] for a in alerts(bank, "job")] == [other]


def test_scoring_before_the_failure_does_not_clear_it(bank, run_cli, env, second_model, tmp_path):
    """OPS-04, MLO-05, contract: the date must have been scored *since*. After a rollback the old list is there, from
    the model that was rolled back, but the rescoring that failed still matters."""
    batch = new_batch(bank, tmp_path)
    [rules] = [m["id"] for m in bank.get("risk_lead", "/models") if m["status"] == "active"]
    ok(register(run_cli, env, *second_model, "risk_lead"))
    [second] = [m["id"] for m in bank.get("risk_lead", "/models") if m["status"] == "active"]
    assert second != rules
    work(bank)
    r = bank.call("risk_lead", "POST", f"/models/{second}/rollback")
    assert r.status_code == 200 and r.json()["rescoring"] == T, r.text
    job = newest_job(bank)
    with broken(bank):
        work(bank)
    assert [a["job_id"] for a in alerts(bank, "job")] == [job]
    assert retry(bank, job).status_code == 200
    work(bank)
    assert alerts(bank, "job") == []
    assert bank.get("risk_lead", "/monitoring")["model_id"] == rules
    assert len(runs(bank, batch)) == 2, "one for each model"


def test_messages_name_no_loan_or_borrower(bank, run_cli, env, tmp_path):
    """OPS-04, SEC-06, contract: also when the fault itself names them. `alerts` checks every message."""
    new_batch(bank, tmp_path)
    bank.sql(FAIL.format(t="loan_score"))
    try:
        work(bank)
        assert len(alerts(bank, "job")) == 1
    finally:
        bank.sql("DROP TRIGGER fail_loan_score ON loan_score")
        bank.sql("DROP FUNCTION fail_loan_score()")
    done = run_cli("status", env=env)
    assert done.returncode == 1 and T in done.stdout
    assert not IDS.search(done.stdout + done.stderr)


# --- alerts: a queue that does not move ----------------------------------------------------------------------------


def test_job_waiting_over_15_minutes_alerts(bank, tmp_path):
    """OPS-04, E-OPS-02: the worker is stopped. One alert, since the oldest was queued; gone once the jobs have run."""
    new_batch(bank, tmp_path)
    first = newest_job(bank)
    assert alerts(bank, "queue") == []
    age(bank, first, "14 minutes")
    assert alerts(bank, "queue") == []
    age(bank, first, "2 minutes")
    [alert] = alerts(bank, "queue")
    assert about(alert["since"], datetime.now(UTC) - timedelta(minutes=16))

    new_batch(bank, tmp_path)
    second = newest_job(bank)
    assert second != first
    age(bank, second, "3 hours")
    [alert] = alerts(bank, "queue")
    assert about(alert["since"], datetime.now(UTC) - timedelta(hours=3))
    work(bank)
    assert alerts(bank, "queue") == []


def test_old_finished_or_retried_jobs_are_not_waiting(bank, tmp_path):
    """OPS-04, contract: only the time in the queue counts, and a retry puts the job in the queue now."""
    job, _ = failed_job(bank, tmp_path)
    age(bank, job, "3 hours")
    assert alerts(bank, "queue") == []
    assert retry(bank, job).status_code == 200
    assert alerts(bank, "queue") == []
    age(bank, job, "16 minutes")
    assert len(alerts(bank, "queue")) == 1
    work(bank)
    age(bank, job, "3 hours")
    assert alerts(bank, "queue") == []


# --- alerts: backups -----------------------------------------------------------------------------------------------


def test_no_backup_ever_alerts(bank):
    """OPS-03, E-OPS-02: also when the only attempts failed. There is no `since`."""
    [alert] = alerts(bank, "backup")
    assert alert["since"] is None
    backups(bank, (1, "disk full"))
    [alert] = alerts(bank, "backup")
    assert alert["since"] is None


@pytest.mark.parametrize("attempts, good_since", [
    pytest.param([(1, None)], None, id="fresh"),
    pytest.param([(19.5, None)], None, id="under-20-hours"),
    pytest.param([(40, None), (28, None), (3, None)], None, id="old-ones-before-a-fresh-one"),
    pytest.param([(5, "disk full"), (4.8, "disk full"), (4, None)], None, id="good-after-failures"),
    pytest.param([(20.5, None)], 20.5, id="over-20-hours"),
    pytest.param([(20.5, None, 2)], 20.5, id="counted-from-the-start"),
    pytest.param([(13, None), (1, "disk full")], 13, id="last-attempt-failed"),
    pytest.param([(30, None), (18, "disk full"), (1, "disk full")], 30, id="old-and-failed"),
])
def test_backup_alert(bank, attempts, good_since):
    """OPS-03, E-OPS-02: at most one alert, when the last good one is too old or the last attempt failed."""
    alerts(bank)
    backups(bank, *attempts)
    found = alerts(bank, "backup")
    assert len(found) == (good_since is not None)
    if found:
        assert about(found[0]["since"], datetime.now(UTC) - timedelta(hours=good_since))


# --- running a job again -------------------------------------------------------------------------------------------


def test_only_a_failed_job_can_be_retried(bank, tmp_path):
    """OPS-04, contract: 404 for no such job; 409 while it waits and once it is done; nothing is logged or queued."""
    bank.get("admin", "/alerts")
    before = last_event(bank)
    assert retry(bank, 999999999).status_code == 404
    batch = new_batch(bank, tmp_path)
    job = newest_job(bank)
    assert retry(bank, job).status_code == 409
    assert work(bank) == 1
    assert retry(bank, job).status_code == 409
    assert work(bank) == 0
    assert events(bank, "retry_job", before) == []
    assert len(runs(bank, batch)) == 1


def test_of_concurrent_retries_one_succeeds(bank, tmp_path):
    """OPS-04, E-OPS-02: eight at once give one 200 and seven 409, one audit event and one run."""
    from fastapi.testclient import TestClient

    job, batch = failed_job(bank, tmp_path)
    before, start = last_event(bank), Barrier(8)

    def press(_):
        mine = Bank(TestClient(bank.client.app, base_url="https://testserver"), bank.db_url, bank.data, bank.as_of, bank.weeks)
        mine._tokens = dict(bank._tokens)
        start.wait(30)
        return retry(mine, job).status_code

    with ThreadPoolExecutor(8) as pool:
        codes = sorted(pool.map(press, range(8)))
    assert codes == [200] + [409] * 7
    assert len(events(bank, "retry_job", before)) == 1
    assert work(bank) == 1
    assert len(runs(bank, batch)) == 1
    assert bank.get("auditor", "/audit/check")["ok"]


def test_scoring_again_after_a_retry_makes_no_second_run(bank, run_cli, env, tmp_path):
    """OPS-04, contract: one run for each batch, model and date, with the same scores."""
    job, batch = failed_job(bank, tmp_path)
    assert retry(bank, job).status_code == 200
    work(bank)
    [run] = runs(bank, batch)
    stored = lambda: bank.sql("select * from loan_score where run_id = :r order by loan_id", r=run.id)  # noqa: E731
    first = stored()
    ok(run_cli("weekly", "--as-of", T, env=env))
    assert runs(bank, batch) == [run]
    assert stored() == first != []


# --- a crash -------------------------------------------------------------------------------------------------------


def written(bank):
    """How much scoring has stored."""
    return [bank.sql(f"select count(*) from {t}")[0][0] for t in (
        "scoring_run", "loan_score", "reason", "monitoring", "audit_event where action like '%scor%'")]


def test_killed_worker_leaves_the_job_queued_and_nothing_half_done(bank, env, tmp_path):
    """OPS-04, E-OPS-02: the worker is killed in the middle of storing a list; a new one finishes the job.
    A lock on the table of reasons, which are stored after the run and its scores, holds the first worker there."""
    batch = new_batch(bank, tmp_path)
    job, before = newest_job(bank), written(bank)
    blocked = "select pid from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
    engine = sa.create_engine(bank.db_url)
    try:
        with open(tmp_path / "killed.log", "wb") as log, engine.connect() as holder:
            holder.execute(sa.text("LOCK TABLE reason IN SHARE MODE"))
            p = subprocess.Popen([sys.executable, "-m", "mizan", "worker"], stdout=log, stderr=subprocess.STDOUT,
                                 env={**os.environ, **env}, start_new_session=True)
            try:
                [(pid,)] = wait_for(lambda: bank.sql(blocked))
                assert p.poll() is None
            finally:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            holder.rollback()
    finally:
        engine.dispose()
    wait_for(lambda: not bank.sql("select 1 from pg_stat_activity where pid = :p", p=pid))

    assert written(bank) == before
    state = scoring(bank, batch)
    assert (state["status"], state["error"]) == ("queued", None)

    with process(tmp_path / "next.log", "worker", **env) as p:
        wait_for(lambda: scoring(bank, batch)["status"] != "queued")
        assert p.poll() is None
    assert scoring(bank, batch)["status"] == "done" and newest_job(bank) == job
    [run] = runs(bank, batch)
    assert bank.get("risk_lead", "/worklist")["total_flagged"] == 12
    assert bank.sql("select loan_id from loan_score s where run_id = :r and flagged and not exists "
                    "(select 1 from reason x where x.run_id = s.run_id and x.loan_id = s.loan_id)", r=run.id) == []
    assert bank.get("auditor", "/audit/check")["ok"]
    assert alerts(bank, "job") == [] and alerts(bank, "queue") == []


# --- commands ------------------------------------------------------------------------------------------------------


def test_status_command(bank, run_cli, env, tmp_path):
    """OPS-04, E-OPS-02: one line for each alert and exit 1; exit 0 when there is none."""
    job, _ = failed_job(bank, tmp_path)
    done = run_cli("status", env=env)
    assert done.returncode == 1, done.stderr
    backups(bank, (13, None), (1, "disk full"))
    done, listed = run_cli("status", env=env), alerts(bank)
    assert done.returncode == 1, done.stderr
    assert {a["kind"] for a in listed} == {"job", "backup"}
    lines = done.stdout.splitlines()
    assert len(lines) == len(listed) and all(x.startswith("ALERT") for x in lines)
    assert all(any(a["message"] in x for x in lines) for a in listed)

    assert retry(bank, job).status_code == 200
    work(bank)
    backups(bank, (1, None))
    assert alerts(bank) == []
    done = ok(run_cli("status", env=env))
    assert "ALERT" not in done.stdout


def test_job_retry_command(bank, run_cli, env, tmp_path):
    """OPS-04, E-OPS-02: exit 0 once; exit 1 with a reason when it waits already, is unknown or no longer matters."""
    job, batch = failed_job(bank, tmp_path)
    before = last_event(bank)
    ok(run_cli("job", "retry", "--id", job, env=env))
    assert scoring(bank, batch)["status"] == "queued"
    [event] = events(bank, "retry_job", before)
    assert names_job(event, job)
    old, _ = failed_job(bank, tmp_path)
    new_batch(bank, tmp_path)
    waiting = newest_job(bank)
    for refused in (waiting, 999999999, old):
        done = run_cli("job", "retry", "--id", refused, env=env)
        assert done.returncode == 1 and done.stderr.strip(), refused
        assert "Traceback" not in done.stderr
    assert len(events(bank, "retry_job", before)) == 1
    ok(run_cli("audit", "verify", env=env))


def test_restored_command_ends_sessions_and_is_logged(bank, run_cli, env):
    """OPS-03, SEC-05, E-OPS-02: sessions in a restored copy are ended, the restore is on record and the log holds."""
    tokens = [bank.token(who) for who in ("officer", "admin")]
    me = lambda: [bank.call(None, "GET", "/auth/me", token=t).status_code for t in tokens]  # noqa: E731
    assert me() == [200, 200]
    before = last_event(bank)
    try:
        ok(run_cli("db", "restored", "--file", DUMP, env=env))
        assert me() == [401, 401]
    finally:
        bank._tokens.clear()
    [event] = events(bank, "restore_backup", before)
    assert DUMP in event.what
    ok(run_cli("audit", "verify", env=env))
    assert bank.login("officer", PASSWORDS["officer"]).status_code == 200
