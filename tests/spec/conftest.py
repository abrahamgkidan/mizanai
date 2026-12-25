"""Fixtures for the spec tests. `bank` is a small bank with a book, an active rules model, four users and scores."""

from __future__ import annotations

import pytest

from . import support as s


@pytest.fixture(scope="session")
def train_dir(book_dir, tmp_path_factory):
    """The 300-loan book as it was known on 31 December 2023."""
    from run_evals import CUT, truncate

    out = tmp_path_factory.mktemp("train") / "data"
    truncate(book_dir, out, CUT)
    return out


@pytest.fixture(scope="session")
def rules_model(run_cli, train_dir, tmp_path_factory):
    out = tmp_path_factory.mktemp("rules") / "model"
    s.ok(run_cli("train", "--data", train_dir, "--cutoff", "2023-12-31", "--model", out, "--mode", "rules"))
    return out


@pytest.fixture(scope="session")
def rules_backtest(run_cli, book_dir, rules_model, tmp_path_factory):
    from run_evals import E, S

    out = tmp_path_factory.mktemp("bt") / "p.csv"
    s.ok(run_cli("backtest", "--data", book_dir, "--from", S, "--to", E, "--model", rules_model, "--out", out))
    return out


@pytest.fixture(scope="module")
def bank_book(tmp_path_factory):
    """(data folder, last scoring date, number of weeks). A module may override this."""
    return s.review_book().write(tmp_path_factory.mktemp("review") / "data"), s.T, 3


@pytest.fixture(scope="module")
def bank(db_url, run_cli, rules_model, bank_book):
    from fastapi.testclient import TestClient
    from mizan.api import create_app

    data, as_of, weeks = bank_book
    env = {"MIZAN_DATABASE_URL": db_url}
    for role in ("officer", "risk_lead", "auditor", "admin"):
        extra = ["--district", *s.OFFICER_DISTRICTS] if role == "officer" else []
        s.ok(run_cli("user", "create", "--username", role, "--role", role, *extra, "--password-stdin",
                     env=env, input=s.PASSWORDS[role] + "\n"))
    s.ok(run_cli("import", "--data", data, env=env))
    s.ok(run_cli("model", "register", "--model", rules_model, "--approve-as", "risk_lead", env=env))
    s.ok(run_cli("weekly", "--as-of", as_of, "--weeks", weeks, env=env))
    with TestClient(create_app(db_url), base_url="https://testserver") as client:
        yield s.Bank(client, db_url, data, as_of, weeks)
