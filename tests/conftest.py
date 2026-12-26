"""Shared fixtures. Tests may use evals/ as a yardstick; product code may not."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MIZAN_AUDIT_KEY", "0f" * 32)  # for this process and the commands it starts


def _run_cli(*args, env=None, input=None):  # noqa: A002
    return subprocess.run(
        [sys.executable, "-m", "mizan", *map(str, args)],
        env={**os.environ, **(env or {})},
        input=input,
        capture_output=True,
        text=True,
        timeout=300,
    )


@pytest.fixture(scope="session")
def run_cli():
    return _run_cli


@pytest.fixture(scope="session")
def book_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("book") / "data"
    subprocess.run(
        [sys.executable, str(ROOT / "evals/generate_synthetic.py"), "--out", str(out), "--seed", "7", "--loans", "300"],
        check=True,
    )
    return out


@pytest.fixture(scope="module")
def db_url():
    admin = os.environ.get("MIZAN_TEST_DATABASE_URL")
    if not admin:
        pytest.fail("MIZAN_TEST_DATABASE_URL is not set; database tests must not be skipped")
    name = f"mizan_test_{uuid.uuid4().hex[:12]}"
    engine = sa.create_engine(admin, isolation_level="AUTOCOMMIT")
    with engine.connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{name}"'))
    url = sa.engine.make_url(admin).set(database=name).render_as_string(hide_password=False)
    done = _run_cli("db", "upgrade", env={"MIZAN_DATABASE_URL": url})
    assert done.returncode == 0, done.stderr
    yield url
    with engine.connect() as c:
        c.execute(sa.text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    engine.dispose()
