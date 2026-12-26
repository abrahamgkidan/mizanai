"""Alerts of an administrator: which run may clear a failed job (OPS-04)."""

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from mizan import db, jobs, ops, security
from mizan.api import create_app


@pytest.fixture
def c(db_url):
    with db.engine(db_url).connect() as c:
        yield c
        c.rollback()


def test_a_late_run_of_an_older_batch_does_not_clear_the_alert(c):
    add = sa.text(
        "INSERT INTO import_batch (fingerprint, status, rows_total, rows_defective, report, is_current, created_by) "
        "VALUES (:f, 'accepted', 1, 0, '{}', :now, 'test') RETURNING id"
    )
    old, new = (c.execute(add, {"f": f, "now": f == "new"}).scalar() for f in ("old", "new"))
    model = c.execute(
        sa.text(
            "INSERT INTO model_version (kind, sha256, meta, body, run_record) VALUES ('rules', 'x', '{}', '', '{}') "
            "RETURNING id"
        )
    ).scalar()
    job = jobs.enqueue(c, "score", {"as_of": "2025-03-31", "batch_id": new})
    c.execute(sa.text("UPDATE job SET status = 'failed', error = 'no model', finished_at = now() - interval '1 hour'"))
    run = sa.text(
        "INSERT INTO scoring_run (batch_id, model_version_id, as_of, run_record) VALUES (:b, :m, '2025-03-31', '{}')"
    )
    c.execute(run, {"b": old, "m": model})
    assert [a["job_id"] for a in ops.alerts(c) if a["kind"] == "job"] == [job]
    c.execute(run, {"b": new, "m": model})
    assert not [a for a in ops.alerts(c) if a["kind"] == "job"]


def test_a_backup_dated_in_the_future_does_not_count(c):
    """A clock that was ahead for a while must not hide that backups have stopped."""
    add = "INSERT INTO backup (started_at, file, error) VALUES (now() + CAST(:t AS interval), 'f', :e)"
    c.execute(sa.text(add), [{"t": "300 days", "e": None}, {"t": "-21 hours", "e": None}])
    [alert] = ops.alerts(c)
    assert "20 hours" in alert["message"]


def test_a_page_that_asks_for_alerts_does_not_keep_a_session_alive(db_url):
    with db.engine(db_url).begin() as c:
        security.create_user(c, "ada", "a long phrase 123", "admin", [], "test")
    web = TestClient(create_app(db_url), base_url="https://testserver", headers={"X-Mizan-Request": "1"})
    assert web.post("/api/auth/login", json={"username": "ada", "password": "a long phrase 123"}).status_code == 200

    def later(minutes):
        with db.engine(db_url).begin() as c:
            c.execute(
                sa.text("UPDATE app_session SET last_seen = last_seen - make_interval(mins => :m)"), {"m": minutes}
            )

    later(20)
    assert web.get("/api/users").status_code == 200  # a person did this, so the clock starts again
    later(20)
    assert web.get("/api/alerts").status_code == 200
    later(20)
    assert web.get("/api/alerts").status_code == 401
