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


@pytest.fixture(scope="session")
def rules_report(run_cli, book_dir, rules_model, rules_backtest, tmp_path_factory):
    """report.json of the rules model, made from its back-test. No model can be approved without one."""
    from run_evals import DATA_END, E, S

    out = tmp_path_factory.mktemp("rules_report") / "r"
    s.ok(run_cli("report", "--data", book_dir, "--backtest", rules_backtest, "--from", S, "--to", E, "--data-end", DATA_END, "--out", out))
    return out / "report.json"


@pytest.fixture(scope="session")
def second_model(run_cli, book_dir, train_dir, tmp_path_factory):
    """(another rules model, its report)."""
    d = tmp_path_factory.mktemp("second")
    s.ok(run_cli("train", "--data", train_dir, "--cutoff", "2023-11-30", "--model", d / "m", "--mode", "rules"))
    return d / "m", s.make_report(run_cli, book_dir, d / "m", d, "2024-01-01", "2024-06-24", "2025-12-31")


@pytest.fixture(scope="session")
def wide_book(tmp_path_factory):
    """(tables, folder) of a book large enough to train a model on and to measure drift with."""
    import generate_synthetic as G

    tables, out = G.generate(1, 1500), tmp_path_factory.mktemp("wide") / "data"
    G.write(tables, out)
    return tables, out


@pytest.fixture(scope="session")
def wide_train_dir(wide_book, tmp_path_factory):
    from run_evals import CUT, truncate

    out = tmp_path_factory.mktemp("wide_train") / "data"
    truncate(wide_book[1], out, CUT)
    return out


@pytest.fixture(scope="session")
def wide_rules_model(run_cli, wide_train_dir, tmp_path_factory):
    """A rules model whose reference comes from several hundred loans."""
    out = tmp_path_factory.mktemp("wide_rules") / "m"
    s.ok(run_cli("train", "--data", wide_train_dir, "--cutoff", "2023-12-31", "--model", out, "--mode", "rules"))
    return out


@pytest.fixture(scope="module")
def bank_book(tmp_path_factory):
    """(data folder, last scoring date, number of weeks). A module may override this."""
    return s.review_book().write(tmp_path_factory.mktemp("review") / "data"), s.T, 3


@pytest.fixture(scope="module")
def bank(db_url, run_cli, rules_model, rules_report, bank_book):
    from fastapi.testclient import TestClient
    from mizan.api import create_app

    data, as_of, weeks = bank_book
    env = {"MIZAN_DATABASE_URL": db_url}
    s.create_users(run_cli, env)
    s.ok(run_cli("import", "--data", data, env=env))
    s.ok(s.register(run_cli, env, rules_model, rules_report, "risk_lead"))
    s.ok(run_cli("weekly", "--as-of", as_of, "--weeks", weeks, env=env))
    with TestClient(create_app(db_url), base_url="https://testserver") as client:
        yield s.Bank(client, db_url, data, as_of, weeks)
