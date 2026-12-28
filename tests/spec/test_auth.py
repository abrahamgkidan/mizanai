"""E-SEC-01: sign-in and the permission table, enforced on the server."""

from __future__ import annotations

import re

import pytest

from .support import OFFICER_DISTRICTS, PASSWORDS, T, register, upload

ROLES = ("officer", "risk_lead", "auditor", "admin")
OLA, RA = {"officer", "risk_lead", "auditor"}, {"risk_lead", "auditor"}

# (method, path in the contract): roles allowed. SPEC section 8 plus docs/contract.md.
TABLE = {
    ("GET", "/auth/me"): set(ROLES),
    ("POST", "/auth/logout"): set(ROLES),
    ("POST", "/auth/password"): set(ROLES),
    ("GET", "/worklist"): OLA,
    ("GET", "/loans/{loan_id}"): OLA,
    ("POST", "/loans/{loan_id}/decisions"): {"officer", "risk_lead"},
    ("POST", "/capacity"): {"risk_lead"},
    ("GET", "/worklist/export"): OLA,
    ("GET", "/reports/monthly"): RA,
    ("GET", "/reports/monthly/export"): RA,
    ("POST", "/targets"): {"risk_lead"},
    ("GET", "/templates"): RA,
    ("POST", "/templates/{code}"): {"risk_lead"},
    ("POST", "/templates/{code}/withdraw"): {"risk_lead"},
    ("GET", "/reports/performance"): RA,
    ("GET", "/models"): RA,
    ("GET", "/models/{id}/report"): RA,
    ("GET", "/monitoring"): RA,
    ("POST", "/models/{id}/approve"): {"risk_lead"},
    ("POST", "/models/{id}/rollback"): {"risk_lead"},
    ("GET", "/imports"): {"risk_lead", "auditor", "admin"},
    ("POST", "/imports"): {"admin"},
    ("GET", "/imports/{id}/defects.csv"): {"admin"},
    ("GET", "/alerts"): {"admin"},
    ("POST", "/jobs/{id}/retry"): {"admin"},
    ("GET", "/audit"): {"auditor"},
    ("GET", "/audit/check"): {"auditor"},
    ("GET", "/users"): {"auditor", "admin"},
    ("POST", "/users"): {"admin"},
}
WORDING = {"amharic": "ከ {start} እስከ {end}", "approved_by": "Test approver", "approved_on": "2024-01-31"}  # EXP-06
PUBLIC = {("GET", "/health"), ("POST", "/auth/login")}


@pytest.fixture(scope="module")
def request_for(bank):
    """A valid request for each endpoint, so that only the role can cause a refusal."""
    batch = bank.get("admin", "/imports")["items"][0]["id"]
    model = bank.get("risk_lead", "/models")[0]["id"]
    # a finished job: the allowed role gets 409, never the 404 that a missing endpoint would also give
    job = bank.sql(
        "insert into job (kind, payload, status, finished_at) values ('score', jsonb_build_object("
        "'actor', 'admin', 'batch_id', cast(:b as bigint), 'as_of', cast(:t as text)), 'done', now()) returning id", b=batch, t=T)[0][0]

    def make(method, path, who):
        kw = {}
        if path.endswith("/decisions"):
            kw = {"json": {"decision": "keep_watching", "note": "matrix"}}
        elif path == "/capacity":
            kw = {"json": {"capacity": 50}}
        elif path.endswith("/export"):
            kw = {"params": {"format": "xlsx"}}
        elif path == "/targets":
            kw = {"json": {"reviewed": 0.7, "acted": 0.25, "signed_by": "Test signer", "signed_on": "2024-01-31"}}
        elif path == "/templates/{code}":
            kw = {"json": WORDING}
        elif path == "/templates/{code}/withdraw":  # with something to withdraw, so that the allowed role gets 200
            assert bank.call("risk_lead", "POST", "/templates/PERIOD", json=WORDING).status_code == 200
        elif (method, path) == ("POST", "/imports"):
            kw = {"files": upload(bank.data), "data": {"as_of": T}}
        elif (method, path) == ("POST", "/users"):
            kw = {"json": {"username": f"made_by_{who}", "password": "a-long-password-1", "role": "auditor", "districts": []}}
        elif path == "/auth/password":  # the right current password, so a 403 can only come from the role or the header
            same = PASSWORDS.get(who, PASSWORDS["risk_lead"])
            kw = {"json": {"current": same, "new": same}}
        ident = batch if path.startswith("/imports") else job if path.startswith("/jobs") else model
        return path.replace("{loan_id}", "BAD00").replace("{id}", str(ident)).replace("{code}", "PERIOD"), kw

    return make


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("method, path", TABLE)
def test_permission_table(bank, request_for, method, path, role):
    """SEC-02, E-SEC-01: every endpoint x role pair matches the table (BAD00 is in the officer's districts)."""
    url, kw = request_for(method, path, role)
    token = bank.token(role) if path == "/auth/logout" else None
    r = bank.call(role, method, url, token=token, **kw)
    if role not in TABLE[method, path]:
        assert r.status_code == 403, r.text
    elif path.endswith(("/approve", "/rollback")):
        assert r.status_code in (200, 409), r.text
    elif path.endswith("/retry"):
        assert r.status_code == 409, r.text
    else:
        assert r.status_code in (200, 201, 204), r.text


@pytest.mark.parametrize("method, path", TABLE)
def test_unauthenticated_requests_get_401(bank, request_for, method, path):
    """SEC-01, E-SEC-01: no session, or a made-up one, means 401 everywhere except health and login."""
    url, kw = request_for(method, path, "nobody")
    assert bank.call(None, method, url, **kw).status_code == 401
    assert bank.call(None, method, url, token="made-up", **kw).status_code == 401


def test_table_covers_every_endpoint(bank):
    """SEC-02, E-SEC-01: no endpoint exists outside the permission table."""
    norm = lambda p: re.sub(r"\{[^}]+\}", "{}", p)  # noqa: E731
    spec = bank.client.app.openapi()["paths"]
    found = {(m.upper(), norm(p.removeprefix("/api"))) for p, ops in spec.items() if p.startswith("/api/") for m in ops}
    assert found == {(m, norm(p)) for m, p in [*TABLE, *PUBLIC]}


def test_health_needs_no_sign_in(bank):
    """SEC-01, contract: health is public and says nothing else."""
    r = bank.call(None, "GET", "/health")
    assert (r.status_code, r.json()) == (200, {"status": "ok"})


@pytest.mark.parametrize("method, path", [k for k in TABLE if k[0] == "POST"])
def test_post_needs_the_request_header(bank, request_for, method, path):
    """SEC-02, contract: a POST without X-Mizan-Request is refused even for an allowed role."""
    who = sorted(TABLE[method, path])[-1]
    url, kw = request_for(method, path, "headerless")
    assert bank.call(who, method, url, headers={}, **kw).status_code == 403


def test_login_needs_the_request_header(bank):
    """SEC-01, contract: every POST includes login."""
    assert bank.login("auditor", PASSWORDS["auditor"], headers={}).status_code == 403


def test_login_me_logout(bank):
    """SEC-01: login describes the user, sets a protected cookie, and logout ends that session on the server."""
    r = bank.login("officer", PASSWORDS["officer"])
    me = {"username": "officer", "role": "officer", "districts": OFFICER_DISTRICTS}
    assert (r.status_code, r.json()) == (200, me)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    token = re.search(r"mizan_session=([^;]+)", r.headers["set-cookie"]).group(1)
    assert bank.call(None, "GET", "/auth/me", token=token).json() == me
    assert bank.call(None, "POST", "/auth/logout", token=token).status_code == 204
    assert bank.call(None, "GET", "/auth/me", token=token).status_code == 401


def test_password_change_ends_other_sessions(bank):
    """SEC-01, contract: 204; this session goes on, the user's others end, and only the new password signs in."""
    bank.add_user("changer", "auditor")
    old, new = PASSWORDS["changer"], "a-brand-new-password-2"
    here, elsewhere, someone_else = bank.token("changer"), bank.token("changer"), bank.token("auditor")
    r = bank.call(None, "POST", "/auth/password", token=here, json={"current": old, "new": new})
    assert r.status_code == 204, r.text
    status = [bank.call(None, "GET", "/auth/me", token=t).status_code for t in (here, elsewhere, someone_else)]
    assert status == [200, 401, 200]
    assert bank.login("changer", old).status_code == 401
    assert bank.login("changer", new).status_code == 200
    PASSWORDS["changer"] = new


def test_refused_password_change_changes_nothing(bank):
    """SEC-01, contract: 403 for a wrong current password, 422 for a new one under 12 characters."""
    bank.add_user("refused", "auditor")
    old, token, other = PASSWORDS["refused"], bank.token("refused"), bank.token("refused")
    for current, new, want in (("wrong-password-1", "a-brand-new-password-2", 403), (old, "only11chars", 422)):
        r = bank.call(None, "POST", "/auth/password", token=token, json={"current": current, "new": new})
        assert r.status_code == want, r.text
        assert bank.login("refused", new).status_code == 401
    assert bank.call(None, "GET", "/auth/me", token=other).status_code == 200
    assert bank.login("refused", old).status_code == 200


def test_officer_sees_assigned_districts_only(bank):
    """SEC-02: another district's loan is 404 to read or decide on, and absent from the list."""
    everything = bank.get("risk_lead", "/worklist")
    mine = bank.get("officer", "/worklist")
    in_mine = [i for i in everything["items"] if i["district"] in OFFICER_DISTRICTS]
    assert 0 < len(in_mine) < len(everything["items"]), "the review book must flag loans inside and outside D01/D02"
    assert [i["loan_id"] for i in mine["items"]] == [i["loan_id"] for i in in_mine]
    assert [i["rank"] for i in mine["items"]] == list(range(1, len(in_mine) + 1))
    assert mine["total_flagged"] == len(in_mine)
    assert {i["loan_id"] for i in mine["insufficient_history"]["items"]} == {"NEW0", "NEW1"}
    assert mine["insufficient_history"]["count"] == 2
    assert bank.get("officer", "/worklist", district="D03")["items"] == []
    for loan in ("BAD02", "NO_SUCH_LOAN"):  # BAD02 is in D03
        assert bank.call("officer", "GET", f"/loans/{loan}").status_code == 404
        r = bank.call("officer", "POST", f"/loans/{loan}/decisions", json={"decision": "keep_watching", "note": "x"})
        assert r.status_code == 404


def test_officer_without_districts_sees_nothing(bank):
    """SEC-02: no assignment means no loans, not all loans."""
    bank.add_user("newcomer", "officer")
    w = bank.get("newcomer", "/worklist")
    assert w["items"] == [] and w["total_flagged"] == 0 and w["insufficient_history"]["items"] == []
    assert bank.call("newcomer", "GET", "/loans/BAD00").status_code == 404


def test_create_user_rules(bank):
    """SEC-01, contract: 409 for a taken name, 422 for a password under 12 characters or an unknown role."""
    body = {"username": "fresh", "password": "exactly12chr", "role": "auditor", "districts": []}
    post = lambda **k: bank.call("admin", "POST", "/users", json={**body, **k}).status_code  # noqa: E731
    assert post(password="only11chars") == 422
    assert post(role="owner") == 422
    assert post() == 201
    assert post() == 409
    assert "fresh" in {u["username"] for u in bank.get("admin", "/users")["items"]}


def test_passwords_are_hashed(bank):
    """SEC-01: strong password hashing; no user listing or stored row holds the password."""
    stored = [r[0] for r in bank.sql("select to_jsonb(u)::text from app_user u")]
    assert stored
    for row in stored:
        assert re.search(r"argon2|\$2[aby]\$|scrypt|pbkdf2", row)
        assert not any(p in row for p in PASSWORDS.values())
    assert "hash" not in bank.call("admin", "GET", "/users").text.lower()


def test_wrong_password_and_unknown_user_look_the_same(bank):
    """SEC-01: a failed sign-in does not reveal whether the account exists."""
    bank.add_user("probed", "auditor")
    a, b = bank.login("probed", "wrong-password-1"), bank.login("nobody-here", "wrong-password-1")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json() and "set-cookie" not in a.headers


def test_lockout_after_five_failures(bank):
    """SEC-01, contract: five failures lock the account for 15 minutes, even for the right password."""
    bank.add_user("clumsy", "auditor")
    codes = [bank.login("clumsy", "wrong-password-1").status_code for _ in range(5)]
    assert codes[:4] == [401] * 4 and codes[4] in (401, 423)
    assert bank.login("clumsy", PASSWORDS["clumsy"]).status_code == 423
    assert bank.login("auditor", PASSWORDS["auditor"]).status_code == 200, "others are not locked"
    bank.let_time_pass("14 minutes")
    assert bank.login("clumsy", PASSWORDS["clumsy"]).status_code == 423
    bank.let_time_pass("2 minutes")
    assert bank.login("clumsy", PASSWORDS["clumsy"]).status_code == 200


def test_success_clears_the_failure_count(bank):
    """SEC-01: four failures, a success, then one more failure does not lock."""
    bank.add_user("typist", "auditor")
    for attempts in (4, 1):
        for _ in range(attempts):
            assert bank.login("typist", "wrong-password-1").status_code == 401
        assert bank.login("typist", PASSWORDS["typist"]).status_code == 200


def test_session_expires(bank):
    """SEC-01: a session left for a day no longer works."""
    token = bank.token("auditor")
    assert bank.call(None, "GET", "/auth/me", token=token).status_code == 200
    bank.let_time_pass("25 hours")
    assert bank.call(None, "GET", "/auth/me", token=token).status_code == 401


def test_only_a_risk_lead_can_be_named_as_approver(bank, run_cli, second_model):
    """SEC-02, contract: `mizan model register --approve-as` refuses other roles, also with their right password."""
    before = bank.get("risk_lead", "/models")
    active = [m["id"] for m in before if m["status"] == "active"]
    for who in ("officer", "admin", "nobody-here"):
        env, password = {"MIZAN_DATABASE_URL": bank.db_url}, PASSWORDS.get(who, "Correct-horse-nobody-9")
        assert register(run_cli, env, *second_model, who, password).returncode == 1
    assert [m["id"] for m in bank.get("risk_lead", "/models") if m["status"] == "active"] == active
