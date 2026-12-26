"""E-SEC-03: nothing private reaches the logs, and connections are encrypted when set up to be (SEC-06)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
import sqlalchemy as sa

from .support import PASSWORDS, POST, T, review_book, upload

NAME, PASSWORD = "typed.name.7391", "Typed-password-7391"  # a real account, made for this file
IN_WRONG_BOX = "Password-typed-as-name-7391"
UNKNOWN = "unknown.name.7391"
IDS = re.compile(r"B?(?:BAD\d\d|GOOD\d|NEW\d|OLDEVENT)")  # every loan and borrower ID in the book
DB_ERROR = r"\b(?:Programming|Database|Internal|Integrity|DBAPI|Raise)\w*(?:Error|Exception)\b"
FAIL = """CREATE FUNCTION fail_{t}() RETURNS trigger LANGUAGE plpgsql AS
 $$ BEGIN RAISE EXCEPTION 'cannot store loan % of B%', NEW.loan_id, NEW.loan_id; END $$;
 CREATE TRIGGER fail_{t} BEFORE INSERT ON {t} FOR EACH ROW EXECUTE FUNCTION fail_{t}()"""


# --- helpers -------------------------------------------------------------------------------------------------------


@contextmanager
def process(log, *args, **env):
    """A real `mizan` command that keeps running, with everything it prints in the file `log`."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1", **env}
    with open(log, "wb") as f:
        p = subprocess.Popen([sys.executable, "-m", "mizan", *args], stdout=f, stderr=subprocess.STDOUT, env=env)
    try:
        yield p
    finally:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(what, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := what():
            return found
        time.sleep(0.2)
    pytest.fail("timed out")


def client(port, scheme="http", **kw):
    return httpx.Client(
        base_url=f"{scheme}://127.0.0.1:{port}/api",
        trust_env=False,
        timeout=20,
        limits=httpx.Limits(max_keepalive_connections=0),
        **kw,
    )


def healthy(c, p, log):
    def ask():
        assert p.poll() is None, log.read_text()
        try:
            return c.get("/health").status_code == 200
        except httpx.TransportError:
            return False

    wait_for(ask)


def raw(port, data: bytes):
    """Bytes straight to the socket; the answer does not matter."""
    with socket.create_connection(("127.0.0.1", port), 5) as s:
        s.settimeout(3)
        s.sendall(data)
        try:
            s.shutdown(socket.SHUT_WR)
            while s.recv(4096):
                pass
        except OSError:
            pass


# --- logs ----------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def session(bank, tmp_path_factory):
    """Use a real server and worker, well and badly. Returns (server log, worker log, tokens, status codes)."""
    d = tmp_path_factory.mktemp("logs")
    web, work, port, tokens, codes = d / "web.log", d / "worker.log", free_port(), [], {}
    bank.add_user("placeholder", "auditor")
    body = {"username": NAME, "password": PASSWORD, "role": "risk_lead", "districts": []}
    env = {"MIZAN_DATABASE_URL": bank.db_url}
    with process(web, "serve", "--host", "127.0.0.1", "--port", str(port), **env) as p, client(port) as c:
        healthy(c, p, web)

        def login(name, password):
            content = json.dumps({"username": name, "password": password})
            r = c.post("/auth/login", content=content, headers={**POST, "Content-Type": "application/json"})
            c.cookies.clear()
            if r.status_code == 200:
                tokens.append(re.search(r"mizan_session=([^;]+)", r.headers["set-cookie"]).group(1))
            return r.status_code

        def call(token, method, path, **kw):
            r = c.request(method, path, headers={**POST, "Cookie": f"mizan_session={token}"}, **kw)
            c.cookies.clear()
            return r.status_code

        # ordinary use
        assert login("admin", PASSWORDS["admin"]) == 200
        admin = tokens[-1]
        assert call(admin, "POST", "/users", json=body) == 201
        assert login(NAME, PASSWORD) == 200
        lead = tokens[-1]
        assert [login(NAME, "Wrong-" + PASSWORD), login(UNKNOWN, PASSWORD), login(IN_WRONG_BOX, "x")] == [401] * 3
        decide = lambda loan, **k: call(  # noqa: E731
            lead,
            "POST",
            f"/loans/{loan}/decisions",
            json={"decision": "keep_watching", "note": f"about B{loan}", **k},
        )
        assert call(lead, "GET", "/worklist") == call(lead, "GET", "/loans/BAD00") == 200
        assert decide("BAD00") == 201

        # invalid input
        assert decide("BAD01", decision="BBAD01") == 422
        assert decide("BAD01", corrects_id="BBAD01") == 422
        assert call(lead, "GET", "/loans/BBAD01") == call(lead, "GET", "/no-such-page/BAD01") == 404
        call(lead, "GET", "/worklist", params={"district": "BBAD01", "sector": "BAD01"})
        call(admin, "POST", "/users", json={**body, "password": [PASSWORD], "role": "BBAD01"})
        call(admin, "GET", "/imports/BAD01/defects.csv")
        c.post("/auth/login", content=f'{{"username": "{NAME}", "password": "{PASSWORD}"', headers=POST)
        # text that PostgreSQL or UTF-8 cannot hold, so an error may arise with the text inside it
        for odd in ("\0", "\ud800"):
            login(IN_WRONG_BOX + odd, PASSWORD + odd)
            call(
                lead,
                "POST",
                "/loans/BAD01/decisions",
                content=json.dumps({"decision": "keep_watching", "note": "BBAD01" + odd}).encode(),
            )
        call(lead, "GET", "/loans/BAD01%00")
        call(lead, "GET", "/loans/BAD01%ff")
        broken = upload(bank.data)
        broken["loans"] = ("BAD01.csv", b"loan_id,borrower_id\nBAD01,BBAD01\n\xff\xfe,BAD02\n", "text/csv")
        call(admin, "POST", "/imports", files=broken, data={"as_of": T})
        call(admin, "POST", "/imports", files=upload(bank.data), data={"as_of": "BAD01"})

        # malformed HTTP
        cookie = f"Cookie: mizan_session={lead}\r\n".encode()
        raw(port, b"GET /api/loans/BAD01 HTTP/9.9\r\n" + cookie + b"\r\n")
        raw(port, b"BAD01 BBAD01 " + lead.encode() + b"\r\n\r\n")
        raw(port, b"GET /api/loans/BAD01 HTTP/1.1\r\nHost: x\r\nbroken BBAD01\r\n" + cookie + b"\r\n")
        raw(
            port,
            b"POST /api/auth/login HTTP/1.1\r\nHost: x\r\nX-Mizan-Request: 1\r\nContent-Length: 900\r\n\r\n"
            + json.dumps({"username": NAME, "password": PASSWORD}).encode(),
        )
        raw(
            port,
            b"GET /api/loans/BAD01 HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: AAAAAAAAAAAAAAAAAAAAAA==\r\n" + cookie + b"\r\n",
        )

        # the database fails while holding a loan ID
        bank.sql(FAIL.format(t="review_decision"))
        codes["trigger"] = decide("BAD01")
        bank.sql("DROP TRIGGER fail_review_decision ON review_decision")
        bank.sql("ALTER TABLE review_decision ADD CONSTRAINT trip CHECK (note <> 'BBAD01 trips') NOT VALID")
        codes["constraint"] = decide("BAD01", note="BBAD01 trips")
        bank.sql("ALTER TABLE review_decision DROP CONSTRAINT trip")
        bank.sql("ALTER TABLE reason RENAME TO reason_gone")
        codes["missing_table"] = call(lead, "GET", "/loans/BAD01")
        bank.sql("ALTER TABLE reason_gone RENAME TO reason")
        bank.sql("ALTER TABLE login_failure RENAME TO login_failure_gone")
        codes["sign_in"] = login(IN_WRONG_BOX, PASSWORD)
        bank.sql("ALTER TABLE login_failure_gone RENAME TO login_failure")
        assert call(lead, "GET", "/loans/BAD01") == 200, "the server goes on"

        # a queued job that fails while holding a loan ID
        bank.sql(FAIL.format(t="loan_score"))
        new = review_book().loan("GOOD9").write(d / "new")
        assert call(admin, "POST", "/imports", files=upload(new), data={"as_of": T}) == 201
        assert bank.sql("select count(*) from job")[0][0] == 1
        with process(work, "worker", **env):
            wait_for(lambda: bank.sql("select 1 from job where error is not null or finished_at is not null"), 40)
            time.sleep(0.5)
        bank.sql("DROP TRIGGER fail_loan_score ON loan_score")
        assert call(lead, "POST", "/auth/logout") == 204
    return web.read_text(errors="replace"), work.read_text(errors="replace"), tokens, codes


@pytest.mark.parametrize("which", ["web", "worker"])
def test_nothing_private_in_the_logs(session, which):
    """SEC-06, E-SEC-03: no loan ID, borrower ID, typed user name, password or session token, whatever went wrong."""
    log, tokens = session[which == "worker"], session[2]
    assert sorted(set(IDS.findall(log))) == []
    secrets = [NAME, UNKNOWN, IN_WRONG_BOX, PASSWORD, *PASSWORDS.values(), *tokens, os.environ["MIZAN_AUDIT_KEY"]]
    assert [s for s in secrets if s in log] == []


@pytest.mark.parametrize("which", ["web", "worker"])
def test_unexpected_errors_are_logged_by_type_and_place(session, which):
    """SEC-06, contract: enough is left to find the fault: the error's type and where in the code it passed."""
    if which == "web":
        assert [session[3][k] for k in ("trigger", "missing_table", "sign_in")] == [500] * 3
        assert session[3]["constraint"] >= 400
    log = session[which == "worker"]
    assert re.search(DB_ERROR, log), log[-2000:]
    assert re.search(r"\w+\.py\b|mizan[/.]\w+\W+(?:line\W+)?\d+", log), log[-2000:]
    assert "cannot store loan" not in log and "trips" not in log, "the message is left out"


# --- encryption ----------------------------------------------------------------------------------------------------


def certificate(folder, name, san):
    cert, key = folder / f"{name}.pem", folder / f"{name}.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-subj",
            f"/CN={name}",
            "-addext",
            f"subjectAltName={san}",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.fixture(scope="module")
def certs(tmp_path_factory):
    d, here = tmp_path_factory.mktemp("tls"), "DNS:localhost,IP:127.0.0.1"
    return {
        "here": certificate(d, "here", here),
        "other": certificate(d, "other", here),
        "elsewhere": certificate(d, "elsewhere", "DNS:elsewhere.example"),
    }


def test_serve_over_https(db_url, certs, tmp_path):
    """SEC-06, contract: with a certificate and key, HTTPS works and plain HTTP is refused."""
    (cert, key), port, log = certs["here"], free_port(), tmp_path / "log"
    env = {"MIZAN_DATABASE_URL": db_url, "MIZAN_TLS_CERT": str(cert), "MIZAN_TLS_KEY": str(key)}
    trust = ssl.create_default_context(cafile=str(cert))
    with process(log, "serve", "--host", "127.0.0.1", "--port", str(port), **env) as p:
        wait_for(lambda: p.poll() is not None or not socket.socket().connect_ex(("127.0.0.1", port)))
        with client(port, "https", verify=trust) as c:
            r = c.get("/health")
            assert (r.status_code, r.json()) == (200, {"status": "ok"})
        with client(port) as c, pytest.raises(httpx.TransportError):
            c.get("/health")


def make_user(run_cli, url, ca, name):
    """Run a command that needs the database; returns whether it succeeded."""
    done = run_cli(
        "user",
        "create",
        "--username",
        name,
        "--role",
        "auditor",
        "--password-stdin",
        env={"MIZAN_DATABASE_URL": url, "MIZAN_DATABASE_CA": str(ca)},
        input="a-long-password-1\n",
    )
    return done.returncode == 0


def user_exists(url, name):
    engine = sa.create_engine(url)
    with engine.connect() as c:
        found = c.execute(sa.text("select count(*) from app_user where username = :n"), {"n": name}).scalar()
    engine.dispose()
    return found == 1


def test_no_plain_text_database_connection_when_a_ca_is_set(db_url, run_cli, certs, tmp_path):
    """SEC-06, contract: the test database offers no TLS, so the command fails rather than fall back."""
    for n, ca in enumerate([certs["here"][0], tmp_path / "missing.pem"]):
        assert not make_user(run_cli, db_url, ca, f"plain{n}")
        assert not user_exists(db_url, f"plain{n}")


@contextmanager
def tls_database(db_url, cert, key):
    """The test database behind a small TLS front, as a PostgreSQL server with ssl=on would answer. Gives its URL."""
    url, ctx = sa.engine.make_url(db_url), ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    loop, port = asyncio.new_event_loop(), free_port()

    async def pump(reader, writer):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()

    async def serve(reader, writer):
        try:
            if await reader.readexactly(8) != b"\x00\x00\x00\x08\x04\xd2\x16\x2f":  # not an SSLRequest: refuse
                return
            writer.write(b"S")
            await writer.drain()
            await writer.start_tls(ctx)
            up_reader, up_writer = await asyncio.open_connection(url.host, url.port or 5432)
            await asyncio.gather(pump(reader, up_writer), pump(up_reader, writer))
        except (OSError, EOFError):
            pass
        finally:
            writer.close()

    server = loop.run_until_complete(asyncio.start_server(serve, "127.0.0.1", port))
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    try:
        yield url.set(host="127.0.0.1", port=port).render_as_string(hide_password=False)
    finally:
        loop.call_soon_threadsafe(server.close)
        loop.call_soon_threadsafe(loop.stop)
        thread.join()


@pytest.mark.parametrize(
    "presented, trusted, works",
    [("here", "here", True), ("here", "other", False), ("elsewhere", "elsewhere", False)],
    ids=["right_certificate", "unknown_authority", "wrong_name"],
)
def test_database_certificate_is_checked(db_url, run_cli, certs, presented, trusted, works):
    """SEC-06, contract: the server's certificate and its name are both checked."""
    name = f"tls_{presented}_{trusted}"
    with tls_database(db_url, *certs[presented]) as url:
        assert make_user(run_cli, url, certs[trusted][0], name) == works
    assert user_exists(db_url, name) == works
