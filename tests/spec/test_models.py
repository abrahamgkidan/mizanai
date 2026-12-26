"""E-MLO-02: a model goes live only when the credit-risk lead approves its report, and can be rolled back.

The tests run in order on one small bank: first nothing is active, then models are approved and rolled back.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from . import support as s
from .test_logs import process, wait_for

BOUND = 60  # seconds; MLO-05 allows five minutes


@pytest.fixture(scope="module")
def trained_model(run_cli, book_dir, wide_train_dir, tmp_path_factory):
    """(a trained model, its report). Its scores differ from the rules."""
    d = tmp_path_factory.mktemp("trained")
    s.ok(run_cli("train", "--data", wide_train_dir, "--cutoff", "2023-12-31", "--model", d / "m"))
    assert json.loads((d / "m" / "model.json").read_text())["kind"] != "rules", "weak test data"
    return d / "m", s.make_report(run_cli, book_dir, d / "m", d, "2024-01-01", "2024-06-24", "2025-12-31")


@pytest.fixture(scope="module")
def desk(db_url, run_cli, tmp_path_factory):
    """Users and a book, but no model."""
    from fastapi.testclient import TestClient
    from mizan.api import create_app

    env = {"MIZAN_DATABASE_URL": db_url}
    data = s.review_book().write(tmp_path_factory.mktemp("models") / "data")
    with ThreadPoolExecutor(2) as pool:
        users = pool.submit(s.create_users, run_cli, env)
        s.ok(run_cli("import", "--data", data, env=env))
        users.result()
    with TestClient(create_app(db_url), base_url="https://testserver") as client:
        d = s.Bank(client, db_url, data, s.T, 1)
        d.env = env
        yield d


@pytest.fixture(scope="module")
def models(desk, run_cli, rules_model, rules_report, trained_model, second_model, wide_rules_model):
    """Ids of four candidates: `rules`, `trained` and `spare` with a report, `bare` without."""
    made = {"bare": (wide_rules_model, None), "rules": (rules_model, rules_report), "spare": second_model, "trained": trained_model}
    ids = {}
    for name, (model, report) in made.items():
        s.ok(s.register(run_cli, desk.env, model, report))
        ids[name] = max(listed(desk))
    return SimpleNamespace(**ids)


def listed(desk) -> dict[int, dict]:
    return {m["id"]: m for m in desk.get("risk_lead", "/models")}


def active(desk) -> list[int]:
    return [i for i, m in listed(desk).items() if m["status"] == "active"]


def post(desk, model, step, who="risk_lead"):
    return desk.call(who, "POST", f"/models/{model}/{step}")


def scores(desk):
    """What officers see: the weekly list in order, and the score on every loan page."""
    w = desk.get("risk_lead", "/worklist")
    loans = [f"BAD{i:02d}" for i in range(12)] + [f"GOOD{i}" for i in range(8)]
    pages = {i: desk.get("risk_lead", f"/loans/{i}") for i in loans}
    return [(i["loan_id"], i["score"]) for i in w["items"]], {k: (p["score"], p["flagged"]) for k, p in pages.items()}


# --- nothing is active yet -----------------------------------------------------------------------------------------


def test_registered_models_are_candidates(desk, models, rules_report):
    """MLO-04, E-MLO-02: a new model waits; the list says whether it has a report."""
    m = listed(desk)
    assert {m[i]["status"] for i in vars(models).values()} == {"candidate"}
    assert m[models.bare]["backtest"] is None and m[models.rules]["backtest"] is not None
    assert all(m[i]["approved_by"] is None for i in vars(models).values())
    assert desk.call("risk_lead", "GET", "/reports/performance").status_code == 404, "no model is active"


def test_candidate_report_can_be_read_before_approval(desk, models, rules_report):
    """MLO-04, contract: whoever approves can first read the very report, unchanged; 404 when there is none."""
    for who in ("risk_lead", "auditor"):
        assert desk.get(who, f"/models/{models.rules}/report") == json.loads(rules_report.read_text())
        for ident in (models.bare, 999999):
            assert desk.call(who, "GET", f"/models/{ident}/report").status_code == 404
    for who in ("officer", "admin"):
        assert desk.call(who, "GET", f"/models/{models.rules}/report").status_code == 403


def test_no_approval_without_a_report(desk, models, run_cli, wide_rules_model):
    """MLO-04, E-MLO-02: 409 from the API, exit 1 from the command; the model is stored and stays a candidate."""
    assert post(desk, models.bare, "approve").status_code == 409
    before = set(listed(desk))
    assert s.register(run_cli, desk.env, wide_rules_model, None, "risk_lead").returncode == 1
    assert {listed(desk)[i]["status"] for i in (set(listed(desk)) - before) | {models.bare}} == {"candidate"}
    assert active(desk) == []


def test_report_must_name_this_model(desk, models, run_cli, rules_model, rules_report, wide_rules_model, tmp_path):
    """MLO-04, contract: a report about another model, or about none, is refused, with or without an approver.
    So is a file with the right model's name but no back-test in it."""
    report = json.loads(rules_report.read_text())
    nameless = {k: v for k, v in report.items() if v != s.model_hash(rules_model)}
    assert len(nameless) == len(report) - 1, "the report names its model once"
    (tmp_path / "none.json").write_text(json.dumps(nameless))
    (tmp_path / "stub.json").write_text(json.dumps({"model_sha256": s.model_hash(wide_rules_model)}))
    before = listed(desk)
    cases = [(f, who) for f in (rules_report, tmp_path / "none.json", tmp_path / "stub.json") for who in (None, "risk_lead")]
    with ThreadPoolExecutor(3) as pool:
        done = list(pool.map(lambda c: s.register(run_cli, desk.env, wide_rules_model, *c), cases))
    assert all(d.returncode in (1, 2) and d.stderr.strip() and "Traceback" not in d.stderr for d in done), done
    assert [d.returncode for d in done[4:]] == [1, 1], "not a full back-test report"
    new = [m for i, m in listed(desk).items() if i not in before]
    assert all(m["status"] == "candidate" and m["backtest"] is None for m in [*new, listed(desk)[models.bare]])
    assert active(desk) == []


@pytest.mark.parametrize("who, code", [("officer", 403), ("auditor", 403), ("admin", 403), (None, 401)])
def test_only_the_risk_lead_approves(desk, models, who, code):
    """MLO-04, SPEC section 8: every other role is refused, though the model has its report."""
    assert post(desk, models.rules, "approve", who).status_code == code
    assert listed(desk)[models.rules]["status"] == "candidate"


def test_command_needs_a_lead_with_the_right_password(desk, models, run_cli, rules_model, rules_report):
    """MLO-04, E-MLO-02: a wrong or missing password, another role, an unknown name or a blocked lead: exit 1, still a candidate."""
    desk.add_user("gone", "risk_lead")
    s.ok(run_cli("user", "block", "--username", "gone", env=desk.env))
    before, right = set(listed(desk)), s.PASSWORDS
    tries = {
        "wrong": ("risk_lead", "wrong-password-1"),
        "empty": ("risk_lead", "\n"),
        "not_a_lead": ("officer", right["officer"]),
        "admin": ("admin", right["admin"]),
        "unknown": ("nobody-here", right["risk_lead"]),
        "blocked": ("gone", right["gone"]),
    }
    with ThreadPoolExecutor(3) as pool:
        done = pool.map(lambda t: s.register(run_cli, desk.env, rules_model, rules_report, *t), tries.values())
        codes = dict(zip(tries, (d.returncode for d in done), strict=True))
    assert codes == dict.fromkeys(tries, 1)
    assert {listed(desk)[i]["status"] for i in (set(listed(desk)) - before) | {models.rules}} == {"candidate"}
    without = run_cli("model", "register", "--model", rules_model, "--report", rules_report, "--approve-as", "risk_lead", env=desk.env)
    assert without.returncode != 0, "--approve-as needs --password-stdin"
    assert active(desk) == []


def test_wrong_password_on_the_command_line_counts_towards_the_lock(desk, models, run_cli, rules_model, rules_report):
    """MLO-04, SEC-01, contract: four failures at sign-in and one here lock the account, for this command too."""
    desk.add_user("forgetful", "risk_lead")
    assert [desk.login("forgetful", "wrong-password-1").status_code for _ in range(4)] == [401] * 4
    assert s.register(run_cli, desk.env, rules_model, rules_report, "forgetful", "wrong-password-1").returncode == 1
    assert desk.login("forgetful", s.PASSWORDS["forgetful"]).status_code == 423
    assert s.register(run_cli, desk.env, rules_model, rules_report, "forgetful").returncode == 1
    assert active(desk) == []


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE model_version SET status = 'active' WHERE id = :i",
        "INSERT INTO model_version OVERRIDING SYSTEM VALUE SELECT (jsonb_populate_record(m, "
        """'{"id": 900000, "sha256": "other", "status": "active"}')).* FROM model_version m WHERE id = :i""",
    ],
    ids=["update", "insert"],
)
def test_database_refuses_an_active_model_nobody_approved(desk, models, statement):
    """MLO-04, E-MLO-02: also for someone with direct access, and with no other model in the way."""
    assert active(desk) == []
    with pytest.raises(sa.exc.DBAPIError):
        desk.sql(statement, i=models.rules)
    assert active(desk) == []


def test_nothing_is_scored_without_an_approved_model(desk, models, run_cli):
    """MLO-04, E-MLO-02: candidates with good reports are waiting, but none is used; rollback is no way in either."""
    for m in vars(models).values():
        assert post(desk, m, "rollback").status_code == 409
    assert run_cli("weekly", "--as-of", s.T, env=desk.env).returncode != 0
    assert active(desk) == [] and desk.get("risk_lead", "/worklist")["as_of"] is None


# --- approval and rollback -----------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def approved(desk, models):
    """The rules model is approved; nothing has been scored."""
    r = post(desk, models.rules, "approve")
    assert (r.status_code, r.json()) == (200, {"id": models.rules, "status": "active"}), r.text


def test_lead_approves_a_model_with_a_report(desk, models, approved, rules_report):
    """MLO-04: it is the one active model, with the lead's name, and its report is the performance page."""
    assert active(desk) == [models.rules]
    assert listed(desk)[models.rules]["approved_by"] == "risk_lead"
    assert desk.get("risk_lead", "/reports/performance") == json.loads(rules_report.read_text())
    assert post(desk, 999999, "approve").status_code == 404


def test_rollback_needs_a_model_to_return_to(desk, models, approved):
    """MLO-05, contract: 409, and the only approved model stays in use."""
    assert post(desk, models.rules, "rollback").status_code == 409
    assert post(desk, models.trained, "rollback").status_code == 409, "a candidate is not in use"
    assert active(desk) == [models.rules]


def test_rollback_before_the_first_list(desk, models, approved):
    """MLO-05, contract: the earlier model is active again; there is no date to score again."""
    assert post(desk, models.spare, "approve").status_code == 200
    assert active(desk) == [models.spare]
    r = post(desk, models.spare, "rollback")
    assert r.status_code == 200 and r.json()["rescoring"] is None
    assert active(desk) == [models.rules]


@pytest.fixture(scope="module")
def two_lists(desk, models, approved, run_cli):
    """The list as the rules model made it, then as the trained model made it, which is now in use."""
    weekly = lambda: s.ok(run_cli("weekly", "--as-of", s.T, env=desk.env))  # noqa: E731
    weekly()
    first, by_first = scores(desk), desk.get("risk_lead", "/monitoring")["model_id"]
    assert post(desk, models.trained, "approve").status_code == 200
    waiting = scores(desk)
    weekly()
    second, by_second = scores(desk), desk.get("risk_lead", "/monitoring")["model_id"]
    return SimpleNamespace(first=first, waiting=waiting, second=second, by=(by_first, by_second))


def test_scoring_uses_the_approved_model_only(desk, models, two_lists):
    """MLO-04, E-MLO-02: a candidate changes nothing; an approved model is used from the next run."""
    assert two_lists.by == (models.rules, models.trained)
    assert two_lists.waiting == two_lists.first != two_lists.second


@pytest.mark.parametrize("who, code", [("officer", 403), ("auditor", 403), ("admin", 403), (None, 401)])
def test_only_the_risk_lead_rolls_back(desk, models, two_lists, who, code):
    """MLO-05, SPEC section 8: refused although there is a model to return to."""
    assert post(desk, models.trained, "rollback", who).status_code == code
    assert active(desk) == [models.trained]


def test_rollback_brings_the_earlier_list_back(desk, models, two_lists, tmp_path):
    """MLO-05, E-MLO-02: with only the worker running, the earlier model's list is back well within five minutes."""
    with process(tmp_path / "worker.log", "worker", **desk.env) as p:
        start = time.monotonic()
        r = post(desk, models.trained, "rollback")
        assert r.status_code == 200 and r.json()["rescoring"] == s.T, r.text
        assert active(desk) == [models.rules]
        wait_for(lambda: scores(desk) == two_lists.first, BOUND)
        assert time.monotonic() - start < BOUND
        assert p.poll() is None
    assert desk.get("risk_lead", "/monitoring")["model_id"] == models.rules
    assert listed(desk)[models.trained]["status"] not in ("active", "candidate")


def test_changes_are_in_the_audit_log(desk, models, two_lists):
    """MLO-04, MLO-05, SEC-05: who approved and who rolled back which model."""
    log = desk.get("auditor", "/audit", limit=1000)["items"]
    for word, model in (("approve", models.rules), ("approve", models.trained), ("rollback", models.trained)):
        hits = [e for e in log if word in e["action"] and str(model) in f"{e['object']} {e['detail']}"]
        assert hits and {e["actor"] for e in hits} == {"risk_lead"}, (word, model)


# --- repeatability -------------------------------------------------------------------------------------------------


def test_same_inputs_give_the_same_model_with_its_reference(run_cli, train_dir, rules_model, tmp_path):
    """MLO-02, MLO-03: training again gives the same files and scores, the reference for monitoring included."""
    s.ok(run_cli("train", "--data", train_dir, "--cutoff", "2023-12-31", "--model", tmp_path / "again", "--mode", "rules"))
    assert json.loads((rules_model / "model.json").read_text())["info"]["reference"]
    files = lambda d: {f.name: f.read_bytes() for f in d.iterdir() if f.name != "run.json"}  # noqa: E731
    assert files(rules_model) == files(tmp_path / "again")
    for name, model in (("a", rules_model), ("b", tmp_path / "again")):
        s.score(run_cli, train_dir, model, tmp_path / name, "2023-12-25")
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
