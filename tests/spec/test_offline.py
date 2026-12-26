"""E-SEC-02: works with the network blocked, and never holds write access to the source."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid

import pytest
import sqlalchemy as sa

from .support import PASSWORDS, T, ok, register, review_book

# Loaded by every Python process (and its children) through PYTHONPATH. Loopback, Unix sockets and the test
# database host stay open; anything else is refused and written down, so a swallowed error is still seen.
GUARD = '''
import ipaddress, os, socket
_allowed = {"localhost", "", None, os.environ["GUARD_DB_HOST"]}
_real = {n: getattr(socket.socket, n) for n in ("connect", "connect_ex", "sendto")}
_lookup = socket.getaddrinfo
def _check(host):
    host = host.decode() if isinstance(host, bytes) else host
    if host in _allowed: return
    try:
        if ipaddress.ip_address(host).is_loopback: return
    except ValueError: pass
    with open(os.environ["GUARD_LOG"], "a") as f: f.write(f"{host}\\n")
    raise OSError(f"outbound network blocked by the test: {host}")
def _wrap(name):
    def call(self, *a):
        if self.family in (socket.AF_INET, socket.AF_INET6): _check(a[-1][0])
        return _real[name](self, *a)
    return call
for _n in _real: setattr(socket.socket, _n, _wrap(_n))
def _getaddrinfo(host, *a, **k):
    _check(host)
    found = _lookup(host, *a, **k)
    _allowed.update(x[4][0] for x in found)
    return found
socket.getaddrinfo = _getaddrinfo
'''


@pytest.fixture(scope="module")
def blocked(tmp_path_factory):
    """(environment that blocks the network, log of attempts)."""
    d = tmp_path_factory.mktemp("guard")
    (d / "sitecustomize.py").write_text(GUARD)
    path = os.pathsep.join(filter(None, [str(d), os.environ.get("PYTHONPATH")]))
    url = os.environ.get("MIZAN_TEST_DATABASE_URL")
    host = (sa.engine.make_url(url).host if url else None) or "localhost"
    env = {"PYTHONPATH": path, "GUARD_LOG": str(d / "log"), "GUARD_DB_HOST": host}
    return env, d / "log"


def test_the_guard_itself_works(blocked):
    """SEC-04: without this, the tests below would prove nothing."""
    env, log = blocked
    for call in ("socket.create_connection(('192.0.2.1', 80), 2)", "socket.getaddrinfo('example.com', 443)"):
        done = subprocess.run([sys.executable, "-c", f"import socket; {call}"], env={**os.environ, **env}, capture_output=True, text=True)
        assert done.returncode != 0 and "blocked by the test" in done.stderr
    assert log.read_text().split() == ["192.0.2.1", "example.com"]
    log.unlink()


def test_train_and_score_offline(run_cli, train_dir, blocked, tmp_path):
    """SEC-04, E-SEC-02: training and scoring succeed and do not even try to reach the network."""
    env, log = blocked
    ok(run_cli("train", "--data", train_dir, "--cutoff", "2023-12-31", "--model", tmp_path / "m", env=env))
    ok(run_cli("score", "--data", train_dir, "--as-of", "2023-12-25", "--model", tmp_path / "m", "--out", tmp_path / "s.csv", env=env))
    assert (tmp_path / "s.csv").stat().st_size > 0
    assert not log.exists(), log.read_text()


def test_full_weekly_run_offline(run_cli, db_url, rules_model, rules_report, blocked, tmp_path):
    """SEC-04, E-SEC-02: import, registration and the weekly run succeed with only the database reachable."""
    env, log = {**blocked[0], "MIZAN_DATABASE_URL": db_url}, blocked[1]
    ok(run_cli("user", "create", "--username", "lead", "--role", "risk_lead", "--password-stdin", env=env, input=PASSWORDS["risk_lead"] + "\n"))
    ok(run_cli("import", "--data", review_book().write(tmp_path / "d"), env=env))
    ok(register(run_cli, env, rules_model, rules_report, "lead", PASSWORDS["risk_lead"]))
    ok(run_cli("weekly", "--as-of", T, env=env))
    engine = sa.create_engine(db_url)
    with engine.connect() as c:
        assert c.execute(sa.text("select count(*) from loan_score")).scalar() > 0
    engine.dispose()
    assert not log.exists(), log.read_text()


# --- read-only source ----------------------------------------------------------------------------------------------

WRITERS = {
    "insert": "GRANT INSERT ON source_loans TO {r}",
    "update": "GRANT UPDATE ON source_loans TO {r}",
    "update_one_column": "GRANT UPDATE (sector) ON source_loans TO {r}",
    "delete": "GRANT DELETE ON source_loans TO {r}",
    "truncate": "GRANT TRUNCATE ON source_loans TO {r}",
    "create_tables": "GRANT CREATE ON SCHEMA public TO {r}",
    "inherited": "GRANT {w} TO {r}",
    "read_only_by_default_only": "GRANT INSERT ON source_loans TO {r}; ALTER ROLE {r} SET default_transaction_read_only = on",
}


@pytest.fixture(scope="module")
def source(db_url):
    """role name -> URL, for a source table that `reader` can only select from."""
    tag = uuid.uuid4().hex[:8]
    names = {k: f"mz_{k}_{tag}" for k in ["reader", "group", *WRITERS]}
    engine = sa.create_engine(db_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as c:
        run = lambda q: c.execute(sa.text(q))  # noqa: E731
        run("CREATE TABLE source_loans (loan_id text, sector text)")
        run("INSERT INTO source_loans VALUES ('L1', 'sme')")
        run("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        for role in names.values():
            run(f"CREATE ROLE {role} LOGIN PASSWORD 'pw-{tag}'")
            run(f"GRANT SELECT ON source_loans TO {role}")
        run(f"GRANT INSERT, UPDATE, DELETE ON source_loans TO {names['group']}")
        for k, grants in WRITERS.items():
            for g in grants.split("; "):
                run(g.format(r=names[k], w=names["group"]))
    base = sa.engine.make_url(db_url)
    yield {k: base.set(username=n, password=f"pw-{tag}").render_as_string(hide_password=False) for k, n in names.items()}
    with engine.connect() as c:
        c.execute(sa.text("DROP TABLE source_loans"))
        for role in names.values():
            c.execute(sa.text(f"DROP OWNED BY {role}"))
        for role in names.values():
            c.execute(sa.text(f"DROP ROLE {role}"))
    engine.dispose()


def test_select_only_account_is_accepted(source):
    """SEC-03, E-SEC-02: an account that can only read passes and can read."""
    from mizan.source import assert_read_only, connect

    assert_read_only(source["reader"])
    with connect(source["reader"]) as c:
        assert c.execute(sa.text("select loan_id from source_loans")).scalar() == "L1"


@pytest.mark.parametrize("who", ["owner", *WRITERS])
def test_account_that_can_write_is_refused(source, db_url, who):
    """SEC-03, E-SEC-02: any way of changing the source is refused before a connection is handed out."""
    from mizan.source import assert_read_only, connect

    url = db_url if who == "owner" else source[who]
    with pytest.raises(PermissionError):
        assert_read_only(url)
    with pytest.raises(PermissionError):
        connect(url)


@pytest.mark.parametrize("statement", [
    "INSERT INTO source_loans VALUES ('L2', 'sme')", "UPDATE source_loans SET sector = 'x'", "DELETE FROM source_loans",
    "CREATE TABLE sneaky (a int)", "DROP TABLE source_loans"])
def test_source_connection_rejects_changes(source, statement):
    """SEC-03, E-SEC-02: INSERT, UPDATE, DELETE and DDL fail on the source connection."""
    from mizan.source import connect

    with connect(source["reader"]) as c, pytest.raises(sa.exc.DBAPIError):
        c.execute(sa.text(statement))
        c.commit()
