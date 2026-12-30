"""Database connection, migrations, and storing or loading loan books."""

from __future__ import annotations

import io
import json
import os
import ssl
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from mizan.asof import Portfolio
from mizan.dates import EPOCH
from mizan.ingest import CONTRACT, DATES, Batch
from mizan.trail import record as audit

TABLE_OF = {"loans": "loan", "schedule": "instalment", "payments": "payment", "events": "loan_event",
            "watchlist": "watchlist_entry"}  # fmt: skip
IMPORT_LOCK = 7301


def url_from_env() -> str:
    url = os.environ.get("MIZAN_DATABASE_URL")
    if path := os.environ.get("MIZAN_DATABASE_URL_FILE"):
        url = Path(path).read_text(encoding="utf-8").strip()
    if not url:
        raise RuntimeError("set MIZAN_DATABASE_URL")
    return url


POOL = 10  # kept open in each process, because a new connection takes 50 ms


@lru_cache(maxsize=8)
def engine(url: str) -> sa.Engine:
    u = sa.make_url(url)
    if u.drivername in ("postgres", "postgresql"):
        u = u.set(drivername="postgresql+pg8000")
    ca = os.environ.get("MIZAN_DATABASE_CA")
    args = {"ssl_context": ssl.create_default_context(cafile=ca)} if ca else {}  # checks certificate and name
    # hide_parameters: an error must not carry the values it was given into a log (SEC-06)
    return sa.create_engine(
        u, pool_pre_ping=True, pool_size=POOL, max_overflow=10, connect_args=args, hide_parameters=True
    )


def warm_up(url: str) -> None:
    """Open the whole pool now, so that the first people of the morning do not wait for it (OPS-05)."""
    held = []
    try:
        for _ in range(POOL):
            held.append(engine(url).connect())
    finally:
        for c in held:
            c.close()


def upgrade(url: str) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with engine(url).begin() as c:
        # one migration at a time, even if two containers start together
        c.execute(sa.text("SELECT pg_advisory_xact_lock(7300)"))
        cfg.attributes["connection"] = c
        command.upgrade(cfg, "head")


def copy_in(c: sa.Connection, table: str, frame: pd.DataFrame) -> None:
    """Bulk load. `table` and the column names come from this package, never from a file."""
    buf = io.StringIO()
    frame.to_csv(buf, index=False, header=False)
    raw: Any = c.connection.cursor()
    raw.execute(
        f"COPY {table} ({', '.join(frame.columns)}) FROM STDIN WITH (FORMAT csv, FORCE_NOT_NULL ({_text(frame)}))",
        stream=io.BytesIO(buf.getvalue().encode()),
    )


def _text(frame: pd.DataFrame) -> str:
    return ", ".join(c for c in frame.columns if not pd.api.types.is_numeric_dtype(frame[c])) or frame.columns[0]


def store_batch(url: str, batch: Batch, actor: str) -> tuple[int, bool]:
    """Save a batch and make it current. Returns (id, is_new). The same content again changes nothing (ING-04)."""
    r = batch.report
    status = "accepted" if batch.accepted else "rejected"
    with engine(url).begin() as c:
        c.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": IMPORT_LOCK})
        seen = c.execute(
            sa.text("SELECT id FROM import_batch WHERE fingerprint = :f AND status = :s"),
            {"f": batch.fingerprint, "s": status},
        ).scalar()
        if seen is not None:
            return int(seen), False
        if batch.accepted:
            c.execute(sa.text("UPDATE import_batch SET is_current = false WHERE is_current"))
        new = int(
            c.execute(
                sa.text(
                    "INSERT INTO import_batch (fingerprint, status, is_current, created_by, rows_total, "
                    "rows_defective, report) VALUES (:f, :s, :cur, :by, :n, :d, CAST(:r AS jsonb)) RETURNING id"
                ),
                {"f": batch.fingerprint, "s": status, "cur": batch.accepted, "by": actor, "n": r["rows_total"],
                 "d": r["rows_defective"], "r": json.dumps(r)},
            ).scalar_one()
        )  # fmt: skip
        if batch.accepted:
            for name, table in TABLE_OF.items():
                t = batch.tables[name].copy()
                for col in DATES & set(t.columns):
                    t[col] = t[col].to_numpy().astype("datetime64[D]").astype(str)
                t.insert(0, "batch_id", new)
                copy_in(c, table, t)
            if batch.set_aside:
                rows = pd.DataFrame(sorted(batch.set_aside.items()), columns=["loan_id", "records"])
                copy_in(c, "set_aside", rows.assign(batch_id=new))
        audit(c, actor, "import", f"batch {new}", status=status, rows=r["rows_total"], defective=r["rows_defective"])
        return new, True


def _select(name: str) -> str:
    cols = [f"({c} - DATE '{EPOCH}') AS {c}" if c in DATES else c for c in CONTRACT[name]]
    return f"SELECT {', '.join(cols)} FROM {TABLE_OF[name]} WHERE batch_id = :b"  # noqa: S608  # nosec B608


def load_tables(c: sa.Connection, batch_id: int, loans: list[str] | None = None) -> dict[str, pd.DataFrame]:
    out = {}
    for name, cols in CONTRACT.items():
        q = _select(name) + (" AND loan_id = ANY(:l)" if loans is not None else "")
        rows = c.execute(sa.text(q), {"b": batch_id, "l": loans} if loans is not None else {"b": batch_id}).all()
        t = pd.DataFrame(rows, columns=cols)
        for col in DATES & set(cols):
            t[col] = t[col].astype(np.int64)
        out[name] = t
    return out


@lru_cache(maxsize=1)
def portfolio(url: str, batch_id: int) -> Portfolio:
    """Batches never change once stored, so the arrays can be kept."""
    with engine(url).connect() as c:
        return Portfolio(load_tables(c, batch_id))
