"""E-MLO-01: run records, repeatable scores and reproducing a past run."""

from __future__ import annotations

import hashlib
import json
import shutil

import pytest

from .support import ok, read_scores, review_book

KEYS = {"kind", "data_fingerprint", "code_version", "settings", "seed", "metrics", "output_sha256"}
CUT, START, END = "2023-12-31", "2024-01-01", "2024-06-24"


@pytest.fixture(scope="module")
def trained(run_cli, book_dir, train_dir, tmp_path_factory):
    """Trained twice on the same data in different folders, and once on data that also holds the future."""
    tmp = tmp_path_factory.mktemp("runs")
    shutil.copytree(train_dir, tmp / "copy")
    out = {}
    for name, data in {"a": train_dir, "b": tmp / "copy", "future": book_dir}.items():
        ok(run_cli("train", "--data", data, "--cutoff", CUT, "--model", tmp / name))
        csv = tmp / f"{name}.csv"
        ok(run_cli("backtest", "--data", book_dir, "--from", START, "--to", END, "--model", tmp / name, "--out", csv))
        out[name] = {"model": json.loads((tmp / name / "run.json").read_text()), "csv": csv,
                     "run": json.loads((tmp / f"{name}.csv.run.json").read_text())}
    return out


def test_run_records_are_complete(trained):
    """MLO-01: fingerprint, code version, settings, seed and metrics for training and scoring runs."""
    for rec in (trained["a"]["model"], trained["a"]["run"]):
        assert KEYS <= set(rec)
        assert rec["data_fingerprint"] and rec["code_version"] and rec["settings"]
        assert isinstance(rec["seed"], int) and isinstance(rec["metrics"], dict)
    assert trained["a"]["model"]["kind"] != trained["a"]["run"]["kind"]
    assert trained["a"]["model"]["metrics"], "a training run has metrics"


def test_output_hash_is_the_file_hash(trained):
    """MLO-01: the record identifies the exact output file."""
    for x in trained.values():
        assert x["run"]["output_sha256"] == hashlib.sha256(x["csv"].read_bytes()).hexdigest()


def test_same_data_and_seed_give_identical_scores(trained):
    """MLO-02, E-MLO-01: training and scoring again gives the same bytes, wherever the files are."""
    a, b = trained["a"], trained["b"]
    assert a["csv"].read_bytes() == b["csv"].read_bytes()
    for k in ("data_fingerprint", "code_version", "seed", "metrics"):
        assert a["model"][k] == b["model"][k], k


def test_training_ignores_records_after_the_cutoff(trained):
    """RSK-03, RSK-07: a model trained at the cutoff does not depend on what was recorded later."""
    assert read_scores(trained["a"]["csv"]).equals(read_scores(trained["future"]["csv"]))


def test_fingerprint_follows_content(run_cli, tmp_path, rules_model):
    """MLO-01: one changed amount changes the fingerprint; a copy does not."""
    prints = []
    for i, change in enumerate((False, False, True)):
        b = review_book()
        if change:
            b.t["payments"][0][4] = 1001.0
        out = tmp_path / f"{i}.csv"
        ok(run_cli("score", "--data", b.write(tmp_path / str(i)), "--as-of", "2024-07-29", "--model", rules_model, "--out", out))
        prints.append(json.loads((tmp_path / f"{i}.csv.run.json").read_text())["data_fingerprint"])
    assert prints[0] == prints[1] != prints[2]


def test_past_runs_can_be_reproduced(bank, run_cli, tmp_path):
    """MLO-01, MLO-02, E-MLO-01: `reproduce` passes for each stored run, still passes after a newer import, and
    fails once a stored score is altered."""
    env = {"MIZAN_DATABASE_URL": bank.db_url}
    runs = [r[0] for r in bank.sql("select id from scoring_run order by id")]
    assert runs
    ok(run_cli("reproduce", "--run", runs[0], env=env))
    newer = review_book()
    del newer.t["payments"][:3]
    ok(run_cli("import", "--data", newer.write(tmp_path / "newer"), env=env))
    for r in runs:
        ok(run_cli("reproduce", "--run", r, env=env))
    bank.sql("update loan_score set score = score / 2 + 0.01 where status = 'scored'")
    assert run_cli("reproduce", "--run", runs[-1], env=env).returncode == 1


def test_reproducing_an_unknown_run_fails(bank, run_cli):
    """MLO-01: no silent success."""
    done = run_cli("reproduce", "--run", "999999999", env={"MIZAN_DATABASE_URL": bank.db_url})
    assert done.returncode != 0 and done.stderr.strip()
