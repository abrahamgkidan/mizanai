"""Ways past the audit seal that a review found (SEC-05, E-SEC-03). Each one must stay closed."""

import pytest
import sqlalchemy as sa

from mizan import db, security, trail

OPEN = "ALTER TABLE audit_event DISABLE TRIGGER USER"


@pytest.fixture
def log(db_url):
    engine = db.engine(db_url)
    run(engine, "DROP SCHEMA public CASCADE", "CREATE SCHEMA public")  # each test damages the log, so start afresh
    db.upgrade(db_url)
    with engine.begin() as c:
        for n in range(6):
            trail.record(c, "someone", "view", f"thing {n}")
    assert trail.verify(engine)["ok"]
    return engine


def run(engine, *statements):
    with engine.begin() as c:
        for s in statements:
            c.exec_driver_sql(s)


def test_a_date_moved_to_bc_is_found(log):
    run(log, OPEN, "UPDATE audit_event SET at = (at::text || ' BC')::timestamptz WHERE id = 3")
    assert not trail.verify(log)["ok"]


def test_a_function_of_the_same_name_does_not_hide_a_change(log):
    run(
        log,
        OPEN,
        "CREATE TABLE kept AS SELECT id, jsonb_build_array(id, to_char(at AT TIME ZONE 'UTC', "
        "'YYYY-MM-DD HH24:MI:SS.US BC'), actor, action, object, detail) AS t FROM audit_event",
        "CREATE FUNCTION public.jsonb_build_array(bigint, text, text, text, text, jsonb) RETURNS jsonb "
        "LANGUAGE sql AS 'SELECT t FROM public.kept WHERE id = $1'",
        "UPDATE audit_event SET actor = 'nobody' WHERE id = 3",
    )
    assert not trail.verify(log)["ok"]


def test_a_second_row_with_the_same_number_is_found(log, monkeypatch):
    monkeypatch.setattr(trail, "PAGE", 3)
    copy = "INSERT INTO audit_event SELECT id, at, 'forged', action, object, detail, mac FROM audit_event WHERE id = 3"
    run(log, "ALTER TABLE audit_event DROP CONSTRAINT audit_event_pkey", copy)
    assert not trail.verify(log)["ok"]


def test_signing_the_log_again_leaves_a_late_event(log, db_url):
    with log.connect() as c:
        assert c.execute(sa.text("SELECT id FROM audit_event WHERE action = 'audit_sealed'")).scalars().all() == [1]
    run(
        log,
        OPEN,
        "UPDATE audit_event SET actor = 'nobody' WHERE id = 3",
        "DROP TABLE audit_head, monitoring, backup, listed, list_made, adoption_target, reason_wording",
        "ALTER TABLE audit_event DROP COLUMN mac, ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY",
        "UPDATE alembic_version SET version_num = '0002'",
    )
    db.upgrade(db_url)
    with log.connect() as c:
        assert c.execute(sa.text("SELECT id FROM audit_event WHERE action = 'audit_sealed'")).scalars().all() == [1, 8]


def test_a_wrong_key_writes_nothing_and_does_no_harm(log, monkeypatch):
    right = trail.key().decode()
    monkeypatch.setenv("MIZAN_AUDIT_KEY", "1e" * 32)
    with pytest.raises(RuntimeError, match="not the one"), log.begin() as c:
        trail.record(c, "someone", "view", "thing")
    assert "not the one" in trail.verify(log)["problem"]
    monkeypatch.setenv("MIZAN_AUDIT_KEY", right)
    assert trail.verify(log)["events"] == 7


def test_blocking_an_account_and_refused_sign_ins_are_recorded(log):
    with log.begin() as c:
        security.create_user(c, "abeba", "a long enough phrase", "auditor", [], "admin")
        assert security.sign_in(c, "abeba", "a long enough phrase")[0] == "ok"
        security.block_user(c, "abeba", "admin")
        assert c.execute(sa.text("SELECT count(*) FROM app_session")).scalar() == 0
        for _ in range(security.MAX_FAILURES):
            security.sign_in(c, "abeba", "wrong")
        assert security.sign_in(c, "abeba", "a long enough phrase")[0] == "locked"
        done = c.execute(sa.text("SELECT actor, action FROM audit_event ORDER BY id")).all()
    assert ("admin", "user_block") in done
    assert done[-1] == ("abeba", "sign_in_refused")
    assert trail.verify(log)["ok"]
