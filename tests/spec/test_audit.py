"""E-SEC-03: the audit log records who did what, and any change to it is found (SEC-05)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress

import pytest
import sqlalchemy as sa

from .support import PASSWORDS, POST, T, Bank, ok, register, review_book, upload

KEY = "MIZAN_AUDIT_KEY"
SEAL = re.compile(r"\b\d+-[0-9a-f]{16}\b")
TYPED = "Typed-into-the-wrong-box-7"  # a password entered as the user name


# --- helpers -------------------------------------------------------------------------------------------------------


def events(bank, after=0):
    return bank.sql(
        "select id, actor, action, object, detail::text from audit_event where id > :i order by id", i=after
    )


def last_id(bank):
    return bank.sql("select coalesce(max(id), 0) from audit_event")[0][0]


def check(bank, seal=None):
    """GET /audit/check, with the shape the contract fixes."""
    r = bank.get("auditor", "/audit/check", **({"seal": seal} if seal else {}))
    assert set(r) == {"ok", "events", "seal", "problem"}
    if r["ok"]:
        assert r["problem"] is None and SEAL.fullmatch(r["seal"])
    else:
        assert r["problem"] and r["seal"] is None
    return r


def verify(run_cli, bank, *extra, **env):
    return run_cli("audit", "verify", *extra, env={"MIZAN_DATABASE_URL": bank.db_url, **env})


def view(bank, loan="BAD00"):
    bank.get("risk_lead", f"/loans/{loan}")


def run_sql(bank, *statements):
    """In one transaction, as the database owner, with the append-only triggers off."""
    engine = sa.create_engine(bank.db_url)
    with engine.begin() as c:
        for switch, todo in (("DISABLE", statements), ("ENABLE", ())):
            for table in ("audit_event", "audit_head"):
                c.execute(sa.text(f"ALTER TABLE {table} {switch} TRIGGER USER"))
            for q in todo:
                q, params = (q, {}) if isinstance(q, str) else q
                assert c.execute(sa.text(q), params).rowcount != 0, f"changed nothing: {q}"
    engine.dispose()


def copy_log(bank, name):
    bank.sql(f"CREATE SCHEMA {name}")
    for table in ("audit_event", "audit_head"):
        bank.sql(f"CREATE TABLE {name}.{table} AS TABLE public.{table}")


def put_back(bank, name, tables=("audit_event", "audit_head")):
    engine = sa.create_engine(bank.db_url)
    with engine.begin() as c:
        for table in tables:
            c.execute(sa.text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            c.execute(sa.text(f"DELETE FROM {table}"))
            c.execute(sa.text(f"INSERT INTO {table} OVERRIDING SYSTEM VALUE SELECT * FROM {name}.{table}"))
            c.execute(sa.text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
    engine.dispose()


@contextmanager
def log_kept(bank, name="aside"):
    """Whatever happens to the log inside the block is undone after it."""
    check(bank)  # signs the auditor in, so that later checks add no event of their own
    copy_log(bank, name)
    try:
        yield
    finally:
        put_back(bank, name)
        bank.sql(f"DROP SCHEMA {name} CASCADE")
        assert check(bank)["ok"], "the test did not restore the log"


def assert_found(bank, *statements):
    assert check(bank)["ok"]
    with log_kept(bank):
        run_sql(bank, *statements)
        assert not check(bank)["ok"]


# --- recording -----------------------------------------------------------------------------------------------------


def test_new_database_has_a_log_that_verifies(db_url, run_cli):
    """SEC-05: `mizan db upgrade` leaves a log that passes. (Runs before anything else in this file writes.)"""
    done = ok(run_cli("audit", "verify", env={"MIZAN_DATABASE_URL": db_url}))
    assert SEAL.search(done.stdout)


def _sign_out(b):
    assert b.call(None, "POST", "/auth/logout", token=b.token("officer")).status_code == 204


def _report(b):
    b.get("auditor", "/reports/performance")


def _targets(b):
    body = {"reviewed": 0.7, "acted": 0.25, "signed_by": "Test signer", "signed_on": "2024-01-31"}
    assert b.call("risk_lead", "POST", "/targets", json=body).status_code == 200


def _wording(b, step):
    """Approve an Amharic wording (EXP-06) and, for `withdraw`, take it back."""
    body = {"amharic": "ከ {start} እስከ {end}", "approved_by": "Test approver", "approved_on": "2024-01-31"}
    assert b.call("risk_lead", "POST", "/templates/PERIOD", json=body).status_code == 200
    if step == "withdraw":
        assert b.call("risk_lead", "POST", "/templates/PERIOD/withdraw").status_code == 200


def _decide(b):
    body = {"decision": "keep_watching", "note": f"BBAD00 rang; {PASSWORDS['officer']}"}
    assert b.call("officer", "POST", "/loans/BAD00/decisions", json=body).status_code == 201


def _export(b):
    batch = b.get("admin", "/imports")["items"][0]["id"]
    assert b.call("admin", "GET", f"/imports/{batch}/defects.csv").status_code == 200


def _import(b, tmp_path):
    data = review_book().loan("GOOD9").write(tmp_path / "d")
    r = b.call("admin", "POST", "/imports", files=upload(data), data={"as_of": T})
    assert r.status_code == 201, r.text


def _model(b, step):
    """Approve a second model, or approve it if need be and roll it back."""
    new = max(b.get("risk_lead", "/models"), key=lambda m: m["id"])
    for s in ("approve", "rollback"):
        if s == step or new["status"] != "active":
            r = b.call("risk_lead", "POST", f"/models/{new['id']}/{s}")
            assert r.status_code == 200, r.text
        if s == step:
            return


def _password(b):
    same = PASSWORDS["risk_lead"]
    assert b.call("risk_lead", "POST", "/auth/password", json={"current": same, "new": same}).status_code == 204


# kind: (what is done, actor, pattern for the action, pattern for the object)
KINDS = {
    "sign_in": (lambda b, **k: b.login("officer", PASSWORDS["officer"]), "officer", "sign_?in|login", ""),
    "failed_sign_in": (lambda b, **k: b.login("officer", "wrong-password-1"), "officer", "fail", ""),
    "sign_out": (lambda b, **k: _sign_out(b), "officer", "sign_?out|logout", ""),
    "loan_page": (lambda b, **k: b.get("officer", "/loans/BAD00"), "officer", "view", "BAD00"),
    "weekly_list": (lambda b, **k: b.get("officer", "/worklist"), "officer", "view", ""),
    "performance_report": (lambda b, **k: _report(b), "auditor", "view", ""),
    "decision": (lambda b, **k: _decide(b), "officer", "decision", "BAD00"),
    "export": (lambda b, **k: _export(b), "admin", "export", ""),
    "import": (lambda b, tmp_path, **k: _import(b, tmp_path), "admin", "import", ""),
    "model_approve": (lambda b, **k: _model(b, "approve"), "risk_lead", "approve", ""),
    "model_rollback": (lambda b, **k: _model(b, "rollback"), "risk_lead", "rollback", ""),
    "user_creation": (lambda b, **k: b.add_user("made_for_audit", "auditor"), "admin", "user", "made_for_audit"),
    "password_change": (lambda b, **k: _password(b), "risk_lead", "password", ""),
    "limit_change": (
        lambda b, **k: b.call("risk_lead", "POST", "/capacity", json={"capacity": 49}),
        "risk_lead",
        "^set_capacity$",
        "",
    ),
    "monthly_report": (lambda b, **k: b.get("auditor", "/reports/monthly"), "auditor", "view", ""),
    "targets": (lambda b, **k: _targets(b), "risk_lead", "^set_targets$", ""),
    "wording_approval": (lambda b, **k: _wording(b, "approve"), "risk_lead", "^approve_wording$", ""),
    "wording_withdrawal": (lambda b, **k: _wording(b, "withdraw"), "risk_lead", "^withdraw_wording$", ""),
}


@pytest.fixture(scope="module")
def candidate(bank, run_cli, second_model):
    """A second model waiting for approval."""
    ok(register(run_cli, {"MIZAN_DATABASE_URL": bank.db_url}, *second_model))
    assert len(bank.get("risk_lead", "/models")) == 2


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_of_event_is_recorded(bank, candidate, tmp_path, kind):
    """SEC-05: one more event, with the right person, action and object; the auditor can read it."""
    act, actor, action, obj = KINDS[kind]
    for who in ("officer", "risk_lead", "auditor", "admin"):
        bank.call(who, "GET", "/auth/me")  # sign everyone in first
    start = last_id(bank)
    act(bank, tmp_path=tmp_path)
    new = events(bank, start)
    hits = [e for e in new if e.actor == actor and re.search(action, e.action) and re.search(obj, e.object)]
    assert len(hits) == 1, new
    if kind == "sign_in":
        assert "fail" not in hits[0].action
    listed = {i["id"]: i for i in bank.get("auditor", "/audit", limit=20)["items"]}
    assert (listed[hits[0].id]["actor"], listed[hits[0].id]["action"]) == (actor, hits[0].action)


def test_weekly_list_and_report_views_can_be_told_apart(bank):
    """SEC-05: the event says what was viewed."""
    start = last_id(bank)
    for path in ("/worklist", "/loans/BAD00", "/reports/monthly"):
        bank.get("auditor", path)
    _report(bank)
    seen = [(e.action, e.object) for e in events(bank, start) if e.actor == "auditor" and "sign" not in e.action]
    assert len(seen) == len(set(seen)) == 4, seen


def test_command_line_and_scoring_events(bank, run_cli):
    """SEC-05, contract: users made and scoring runs asked for on the command line are recorded too."""
    from mizan.jobs import run_pending

    actions = {(e.action, e.object) for e in events(bank)}
    assert any("user" in a and o == "officer" for a, o in actions)
    start = last_id(bank)
    ok(run_cli("weekly", "--as-of", "2024-07-08", env={"MIZAN_DATABASE_URL": bank.db_url}))
    run_pending(bank.db_url)
    assert any("scor" in e.action for e in events(bank, start))


def test_no_borrower_id_password_or_token_in_the_log(bank):
    """SEC-05, SEC-06, E-SEC-03: also when one is typed in the wrong place."""
    token = bank.token("officer")
    _decide(bank)
    view(bank)
    bank.login(TYPED, "x")
    bank.login("officer", "wrong-password-1")
    bank.login("officer", PASSWORDS["officer"])
    for path in ("/loans/BBAD00", "/worklist"):
        bank.call(None, "GET", path, token=token, params={"district": "BBAD01"})
    bank.call(None, "POST", "/auth/logout", token=token)
    text = "\n".join(r[0] for r in bank.sql("select to_jsonb(e)::text from audit_event e"))
    assert "BAD00" in text, "loan IDs are kept"
    secrets = [token, TYPED, "wrong-password-1", *PASSWORDS.values(), *bank._tokens.values()]
    assert [s for s in secrets if s in text] == []
    assert re.findall(r"B(?:BAD\d|GOOD\d|NEW\d|OLDEVENT)\w*", text) == []


# --- checking ------------------------------------------------------------------------------------------------------


def test_untouched_log_verifies_and_both_ways_agree(bank, run_cli):
    """SEC-05, contract: exit 0 with the count and the seal; the API gives the same."""
    api = check(bank)
    done = ok(verify(run_cli, bank))
    assert api["ok"] and api["events"] == len(events(bank))
    assert SEAL.findall(done.stdout) == [api["seal"]]
    assert re.search(rf"\b{api['events']}\b", SEAL.sub("", done.stdout))
    assert check(bank) == api, "checking twice gives the same seal"


def test_seal_changes_with_every_event(bank):
    """SEC-05: a seal stands for the log up to one event."""
    seals = [check(bank)["seal"]]
    for _ in range(3):
        view(bank)
        seals.append(check(bank)["seal"])
    assert len(set(seals)) == 4


def test_numbers_lost_to_a_failed_transaction_are_not_a_problem(bank):
    """SEC-05: PostgreSQL skips an event number when a transaction is undone. That is not tampering."""
    bank.sql("select nextval(pg_get_serial_sequence('audit_event', 'id'))")
    view(bank)
    assert check(bank)["ok"]


# --- tampering -----------------------------------------------------------------------------------------------------

FLIP_MAC = (
    "(jsonb_populate_record(audit_event, jsonb_build_object('mac', translate(to_jsonb(audit_event)->>'mac', "
    "'0123456789abcdef', '123456789abcdef0')))).mac"
)
CHANGES = {
    "at": "at = at + interval '1 microsecond'",
    "actor": "actor = actor || 'x'",
    "action": "action = action || 'x'",
    "object": "object = object || 'x'",
    "detail": """detail = detail || '{"x": 1}'""",
    "mac": f"mac = {FLIP_MAC}",
    "text_moved_between_columns": "actor = actor || left(action, 1), action = substr(action, 2)",
}
WHERE = ("first", "middle", "last")


@pytest.fixture(scope="module")
def spot(bank):
    """Row ids: first, middle, the one after the middle, last."""
    ids = [e.id for e in events(bank)]
    m = len(ids) // 2
    assert m >= 2
    return lambda where: {"first": ids[0], "middle": ids[m], "next": ids[m + 1], "last": last_id(bank)}[where]


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("column", CHANGES)
def test_changed_event_is_found(bank, spot, column, where):
    """SEC-05, E-SEC-03: any column of any row."""
    assert_found(bank, f"UPDATE audit_event SET {CHANGES[column]} WHERE id = {spot(where)}")


@pytest.mark.parametrize("where", WHERE)
def test_deleted_event_is_found(bank, spot, where):
    """SEC-05, E-SEC-03: the newest included."""
    assert_found(bank, f"DELETE FROM audit_event WHERE id = {spot(where)}")


@pytest.mark.parametrize("more", [[], ["DELETE FROM audit_head"]], ids=["events", "events_and_head"])
def test_emptied_log_is_found(bank, more):
    """SEC-05, E-SEC-03: deleting everything does not look like a new log."""
    assert_found(bank, "DELETE FROM audit_event", *more)


def test_last_events_deleted_is_found(bank):
    """SEC-05, E-SEC-03: cutting off the tail."""
    assert_found(bank, "DELETE FROM audit_event WHERE id > (select max(id) - 4 from audit_event)")


def _insert(source, new_id, **changes):
    """A copy of row `source`, its mac included, under another id."""
    pairs = "".join(f", '{k}', '{v}'" for k, v in changes.items())
    return (
        f"INSERT INTO audit_event OVERRIDING SYSTEM VALUE SELECT (jsonb_populate_record(e, "
        f"jsonb_build_object('id', {new_id}::bigint{pairs}))).* FROM audit_event e WHERE id = {source}"
    )


@pytest.mark.parametrize("changes", [{}, {"actor": "admin"}], ids=["exact_copy", "forged"])
@pytest.mark.parametrize("where", WHERE)
def test_inserted_event_is_found(bank, spot, where, changes):
    """SEC-05, E-SEC-03: before the first, in a gap, or after the last; each carries a mac that was valid elsewhere."""
    source, new_id = spot("last" if where == "last" else "first"), spot("first") - 1
    if where == "last":
        new_id = source + 1
    elif where == "middle":
        bank.sql("select nextval(pg_get_serial_sequence('audit_event', 'id'))")
        view(bank)
        new_id = last_id(bank) - 1
        if bank.sql("select 1 from audit_event where id = :i", i=new_id):
            pytest.skip("event numbers have no gaps, so nothing can be put between two events")
    assert_found(bank, _insert(source, new_id, **changes))


@pytest.mark.parametrize("pair", [("middle", "next"), ("first", "last")], ids="-".join)
@pytest.mark.parametrize(
    "columns",
    ["at, actor, action, object, detail", "at, actor, action, object, detail, mac"],
    ids=["without_mac", "with_mac"],
)
def test_swapped_events_are_found(bank, spot, pair, columns):
    """SEC-05, E-SEC-03: reordering."""
    view(bank)  # so that first and last differ whatever ran before
    a, b = map(spot, pair)
    values = ", ".join(f"o.{c}" for c in columns.split(", "))
    assert_found(
        bank,
        f"UPDATE audit_event e SET ({columns}) = ROW({values}) FROM audit_event o "
        f"WHERE (e.id, o.id) IN (({a}, {b}), ({b}, {a}))",
    )


def test_renumbered_event_is_found(bank, spot):
    """SEC-05, E-SEC-03: the number is part of the event, since the auditor sees it."""
    a = spot("last")
    assert_found(bank, _insert(a, a + 1000), f"DELETE FROM audit_event WHERE id = {a}")


def test_deleted_head_is_found(bank):
    """SEC-05, E-SEC-03."""
    assert_found(bank, "DELETE FROM audit_head")


def test_changed_head_is_found(bank):
    """SEC-05, E-SEC-03: every column of audit_head except its own key."""
    rows = bank.sql("select * from audit_head")
    assert len(rows) == 1
    key = {
        r[0]
        for r in bank.sql(
            "select a.attname::text from pg_index i join pg_attribute a on a.attrelid = i.indrelid and "
            "a.attnum = any(i.indkey) where i.indisprimary and i.indrelid = 'audit_head'::regclass"
        )
    }
    changed = 0
    for col, v in rows[0]._mapping.items():
        if col in key:
            continue
        if isinstance(v, str):
            v = v[:-1] + ("0" if v[-1] != "0" else "1")
        elif isinstance(v, (bytes, bytearray, memoryview)):
            v = bytes(v)[:-1] + bytes([bytes(v)[-1] ^ 1])
        elif isinstance(v, int):
            v -= 1
        else:
            continue
        assert_found(bank, (f'UPDATE audit_head SET "{col}" = :v', {"v": v}))
        changed += 1
    assert changed


def test_older_head_is_found(bank):
    """SEC-05, E-SEC-03: a genuine but older audit_head under newer events."""
    with log_kept(bank):
        view(bank)
        assert check(bank)["ok"]
        put_back(bank, "aside", ["audit_head"])
        assert not check(bank)["ok"]


def test_cut_log_stays_broken_after_new_events(bank, spot):
    """SEC-05, E-SEC-03: using the system afterwards does not cover up a deletion."""
    with log_kept(bank):
        run_sql(bank, f"DELETE FROM audit_event WHERE id = {spot('last')}")
        with suppress(Exception):  # the server may refuse to go on; it may not hide the gap
            bank.call("risk_lead", "GET", "/loans/BAD00")
        assert not check(bank)["ok"]


def test_command_reports_tampering(bank, run_cli, spot):
    """SEC-05, contract: exit 1, says what is wrong, and prints no seal to note down."""
    with log_kept(bank):
        run_sql(bank, f"UPDATE audit_event SET actor = 'someone' WHERE id = {spot('middle')}")
        done = verify(run_cli, bank)
        assert done.returncode == 1 and (done.stdout + done.stderr).strip()
        assert "Traceback" not in done.stderr and not SEAL.search(done.stdout)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_event SET actor = 'x'",
        "UPDATE audit_event SET mac = mac",
        "DELETE FROM audit_event",
        "TRUNCATE audit_event",
    ],
)
def test_log_is_append_only(bank, statement):
    """SEC-05: ordinary SQL is refused even for the database owner."""
    everything = "select to_jsonb(e)::text from audit_event e order by id"
    before = bank.sql(everything)
    with pytest.raises(sa.exc.DBAPIError, match="audit_event|append|change"):
        bank.sql(statement)
    assert bank.sql(everything) == before and '"mac"' in before[0][0]


# --- seal ----------------------------------------------------------------------------------------------------------


def test_noted_seal_still_fits_after_more_events(bank, run_cli):
    """SEC-05, contract: an earlier seal passes later, and the current one is returned."""
    noted = check(bank)["seal"]
    assert check(bank, noted)["ok"], "the current seal fits too"
    view(bank)
    now = check(bank, noted)
    assert now["ok"] and now["seal"] != noted
    done = ok(verify(run_cli, bank, "--seal", noted))
    assert now["seal"] in SEAL.findall(done.stdout)


def test_wrong_seal_fails(bank, run_cli):
    """SEC-05, contract: altered, unknown or malformed seals never pass."""
    old = check(bank)["seal"]
    view(bank)
    now = check(bank)["seal"]
    (n, code), m = old.split("-"), now.split("-")[0]
    altered = f"{n}-{code[:-1]}{'0' if code[-1] != '0' else '1'}"
    for seal in (
        altered,
        f"{m}-{code}",
        f"99999999-{code}",
        f"0-{code}",
        f"{n}-{code[:4]}",
        f"{n}-",
        code,
        "not-a-seal",
        "7",
        "٣-" + code,
    ):
        r = bank.call("auditor", "GET", "/audit/check", params={"seal": seal})
        assert r.status_code == 422 or (r.status_code == 200 and r.json()["ok"] is False), (seal, r.text)
    assert verify(run_cli, bank, "--seal", altered).returncode == 1
    done = verify(run_cli, bank, "--seal", "not-a-seal")
    assert done.returncode in (1, 2) and "Traceback" not in done.stderr


def test_log_put_back_to_an_older_state_needs_the_seal(bank, run_cli):
    """SEC-05, contract: events and head restored together look right on their own; a later seal shows the loss."""
    with log_kept(bank):
        early = check(bank)["seal"]
        for _ in range(3):
            view(bank)
        late = check(bank)["seal"]
        put_back(bank, "aside")
        assert check(bank)["ok"] and check(bank, early)["ok"]
        assert not check(bank, late)["ok"]
        assert verify(run_cli, bank, "--seal", late).returncode == 1
        for _ in range(3):
            view(bank)  # as many events again, but not the same ones
        assert check(bank)["ok"] and not check(bank, late)["ok"]


# --- key -----------------------------------------------------------------------------------------------------------


def test_wrong_key_fails(bank, run_cli):
    """SEC-05: nobody can vouch for the log without the key."""
    done = verify(run_cli, bank, **{KEY: "1e" * 32})
    assert done.returncode == 1 and "Traceback" not in done.stderr


def test_key_from_a_file(bank, run_cli, monkeypatch, tmp_path):
    """SEC-05, contract: MIZAN_AUDIT_KEY_FILE names a file with the key."""
    good, bad = tmp_path / "good", tmp_path / "bad"
    good.write_text(os.environ[KEY] + "\n")
    bad.write_text("1e" * 32 + "\n")
    monkeypatch.delenv(KEY)
    done = ok(verify(run_cli, bank, MIZAN_AUDIT_KEY_FILE=str(good)))
    assert SEAL.search(done.stdout)
    assert verify(run_cli, bank, MIZAN_AUDIT_KEY_FILE=str(bad)).returncode != 0
    assert verify(run_cli, bank, MIZAN_AUDIT_KEY_FILE=str(tmp_path / "missing")).returncode != 0


def test_without_a_key_nothing_is_written(bank, run_cli, train_dir, monkeypatch, tmp_path):
    """SEC-05, contract: commands that write to the log stop with an error, and so do not act unrecorded."""
    monkeypatch.delenv(KEY)
    monkeypatch.delenv("MIZAN_AUDIT_KEY_FILE", raising=False)
    env = {"MIZAN_DATABASE_URL": bank.db_url}
    data = review_book().loan("GOOD8").write(tmp_path / "d")
    ok(run_cli("train", "--data", train_dir, "--cutoff", "2023-10-31", "--model", tmp_path / "m", "--mode", "rules"))
    tables = ("app_user", "import_batch", "loan", "model_version", "scoring_run", "loan_score", "job", "audit_event")
    counts = lambda: [bank.sql(f"select count(*) from {t}")[0][0] for t in tables]  # noqa: E731
    before = counts()
    commands = {
        "user": (
            ["user", "create", "--username", "unrecorded", "--role", "admin", "--password-stdin"],
            "a-long-password-1\n",
        ),
        "import": (["import", "--data", data], None),
        "model": (["model", "register", "--model", tmp_path / "m"], None),
        "weekly": (["weekly", "--as-of", "2024-06-24"], None),
        "verify": (["audit", "verify"], None),
    }
    with ThreadPoolExecutor(3) as pool:
        done = dict(
            zip(commands, pool.map(lambda c: run_cli(*c[0], env=env, input=c[1]), commands.values()), strict=True)
        )
    assert {k: d.returncode != 0 and bool(d.stderr.strip()) for k, d in done.items()} == dict.fromkeys(commands, True)
    assert counts() == before


def test_serve_does_not_start_without_a_key(bank, monkeypatch):
    """SEC-05, contract: the web server writes to the log, so it stops with an error too."""
    monkeypatch.delenv(KEY)
    monkeypatch.delenv("MIZAN_AUDIT_KEY_FILE", raising=False)
    p = subprocess.Popen(
        [sys.executable, "-m", "mizan", "serve", "--port", "0"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "MIZAN_DATABASE_URL": bank.db_url},
    )
    try:
        assert p.wait(timeout=10) != 0
    except subprocess.TimeoutExpired:
        pytest.fail("the server runs without a key")
    finally:
        p.kill()
        p.wait()


def test_key_never_reaches_the_database(bank):
    """SEC-05, contract: not stored in any table, nor sent in any statement."""
    key, sent = os.environ[KEY], []
    note = lambda conn, cursor, statement, parameters, context, many: sent.append(repr((statement, parameters)))  # noqa: E731
    sa.event.listen(sa.engine.Engine, "before_cursor_execute", note)
    try:
        view(bank)
        bank.login("officer", PASSWORDS["officer"])
        assert check(bank)["ok"]
    finally:
        sa.event.remove(sa.engine.Engine, "before_cursor_execute", note)
    assert any("audit_event" in s for s in sent)
    forms = (key, key.upper(), repr(bytes.fromhex(key))[2:-1])
    assert not [s for s in sent if any(f in s for f in forms)]
    for (table,) in bank.sql("select tablename::text from pg_tables where schemaname = 'public'"):
        for (row,) in bank.sql(f'select t::text from "{table}" t'):
            assert key not in row.lower(), f"the key is in {table}"


# --- many writers --------------------------------------------------------------------------------------------------


def test_concurrent_writers_leave_a_log_that_verifies(bank, run_cli):
    """SEC-05: eight threads of the server and two other processes at once; no event is lost and the chain holds."""
    from fastapi.testclient import TestClient

    for who in ("officer", "risk_lead", "auditor"):
        bank.call(who, "GET", "/auth/me")
    start, rounds = last_id(bank), 5

    def work(n):
        mine = Bank(
            TestClient(bank.client.app, base_url="https://testserver"), bank.db_url, bank.data, bank.as_of, bank.weeks
        )
        mine._tokens = dict(bank._tokens)
        for _ in range(rounds):
            assert mine.login("auditor", PASSWORDS["auditor"], headers=POST).status_code == 200
            mine.get(("officer", "risk_lead")[n % 2], "/loans/BAD00")
            mine.get("auditor", "/worklist")

    def command(n):
        args = ["user", "create", "--username", f"parallel{n}", "--role", "auditor", "--password-stdin"]
        ok(run_cli(*args, env={"MIZAN_DATABASE_URL": bank.db_url}, input="a-long-password-1\n"))

    with ThreadPoolExecutor(10) as pool:
        jobs = [pool.submit(work, n) for n in range(8)] + [pool.submit(command, n) for n in range(2)]
        for j in jobs:
            j.result()
    assert len(events(bank, start)) == 8 * rounds * 3 + 2
    assert check(bank)["ok"]
