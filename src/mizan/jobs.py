"""Model versions, weekly scoring runs, and the database-backed job queue."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import sqlalchemy as sa

from mizan import db, monitor, runs
from mizan import report as reporting
from mizan.dates import to_day, to_iso
from mizan.model import SEED, Model, unpack
from mizan.scoring import OUTPUT_COLUMNS, Scored, score_day

SILENT_DAYS = 14
SILENT_INSTALMENTS = 10

log = logging.getLogger("mizan.jobs")


class Conflict(ValueError):
    """The request does not fit the current state."""


class ModelChanged(Exception):
    """Another model became active while this one was scoring."""


# ---------- models ----------


def register_model(url: str, folder: str | Path, report: dict[str, Any] | None, actor: str) -> int:
    folder = Path(folder)
    meta = json.loads((folder / "model.json").read_text(encoding="utf-8"))
    body = (folder / "model.pkl").read_bytes()
    unpack(body, meta, meta["sha256"])  # refuse a damaged file now rather than on scoring day
    record = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    if report is not None and report.get("model_sha256") != meta["sha256"]:
        raise ValueError("this report was not made with this model")
    if report is not None and not reporting.is_full(report):
        raise ValueError("this file is not a full back-test report; make it with `mizan report`")
    with db.engine(url).begin() as c:
        seen = c.execute(sa.text("SELECT id FROM model_version WHERE sha256 = :s"), {"s": meta["sha256"]}).scalar()
        if seen is not None:
            if report:  # a report can be added once; a reviewed report is never swapped for another
                q = "UPDATE model_version SET report = CAST(:p AS jsonb) WHERE id = :i AND report IS NULL"
                added = c.execute(sa.text(q), {"p": json.dumps(report), "i": seen}).rowcount
                kept = c.execute(sa.text("SELECT report FROM model_version WHERE id = :i"), {"i": seen}).scalar()
                if not added and kept != report:
                    raise ValueError(f"model {seen} already has a different report; train a new model version instead")
                if added:
                    db.audit(c, actor, "model_report", f"model {seen}")
            return int(seen)
        new = c.execute(
            sa.text(
                "INSERT INTO model_version (kind, sha256, meta, body, run_record, report) VALUES "
                "(:k, :s, CAST(:m AS jsonb), :b, CAST(:r AS jsonb), CAST(:p AS jsonb)) RETURNING id"
            ),
            {"k": meta["kind"], "s": meta["sha256"], "m": json.dumps(meta), "b": body, "r": json.dumps(record),
             "p": json.dumps(report) if report else None},
        ).scalar_one()  # fmt: skip
        db.audit(c, actor, "model_register", f"model {new}")
        return int(new)


def approve_model(c: sa.Connection, model_id: int, username: str) -> str:
    c.execute(sa.text("LOCK TABLE model_version IN SHARE ROW EXCLUSIVE MODE"))
    q = "SELECT status, report IS NOT NULL AS has_report FROM model_version WHERE id = :i"
    model = c.execute(sa.text(q), {"i": model_id}).first()
    if model is None:
        raise LookupError("no such model")
    if model.status != "candidate":
        raise Conflict(f"model is already {model.status}")
    if not model.has_report:
        raise Conflict("this model has no back-test report to approve; register it again with its report")
    old = c.execute(
        sa.text("UPDATE model_version SET status = 'retired' WHERE status = 'active' RETURNING id")
    ).scalar()  # fmt: skip
    c.execute(
        sa.text("UPDATE model_version SET status = 'active', approved_by = :u, approved_at = now(), previous_id = :p "
                "WHERE id = :i"),
        {"u": username, "p": old, "i": model_id},
    )  # fmt: skip
    db.audit(c, username, "model_approve", f"model {model_id}", replaced=old)
    return "active"


def rollback_model(c: sa.Connection, model_id: int, username: str) -> tuple[str, str | None]:
    """Returns the model's new status and the date of the list that will be scored again, if there is a list."""
    c.execute(sa.text("LOCK TABLE model_version IN SHARE ROW EXCLUSIVE MODE"))
    row = c.execute(sa.text("SELECT status, previous_id FROM model_version WHERE id = :i"), {"i": model_id}).first()
    if row is None:
        raise LookupError("no such model")
    if row.status != "active":
        raise Conflict("only the active model can be rolled back")
    if row.previous_id is None:
        raise Conflict("there is no earlier model to return to")
    c.execute(sa.text("UPDATE model_version SET status = 'retired' WHERE id = :i"), {"i": model_id})
    c.execute(sa.text("UPDATE model_version SET status = 'active' WHERE id = :i"), {"i": row.previous_id})
    db.audit(c, username, "model_rollback", f"model {model_id}", restored=row.previous_id)
    shown = c.execute(sa.text("SELECT max(as_of) FROM scoring_run")).scalar()
    if shown is None:
        return "retired", None
    enqueue(c, "score", {"as_of": shown.isoformat(), "actor": username})
    return "retired", shown.isoformat()


def load_model(c: sa.Connection, model_id: int) -> Model:
    row = c.execute(sa.text("SELECT body, meta, sha256 FROM model_version WHERE id = :i"), {"i": model_id}).one()
    return unpack(bytes(row.body), row.meta, row.sha256)


# ---------- scoring ----------


def _digest(rows: pd.DataFrame) -> str:
    return hashlib.sha256(rows[OUTPUT_COLUMNS].to_csv(index=False).encode()).hexdigest()


def check_date(as_of: str, recorded: Iterable[int], due: Iterable[int]) -> None:
    """Refuse a date the records cannot describe: payments made after the export would look missed.

    A small lender may go weeks without a payment, so silence alone proves nothing. Silence while instalments
    fall due does.
    """
    day = to_day(as_of)
    if day > to_day(dt.datetime.now(dt.UTC).date()) + 1:  # one day of slack for time zones ahead of UTC
        raise Conflict(f"{as_of} is in the future")
    last = max((int(x) for x in recorded if x <= day), default=None)
    since = sum(1 for x in due if (last is None or x > last) and x <= day)
    if (last is None or day > last + SILENT_DAYS) and since >= SILENT_INSTALMENTS:
        latest = "never" if last is None else to_iso(last)
        raise Conflict(
            f"{since} instalments fell due by {as_of} after the last payment on record ({latest}); "
            "check the date, or import a newer export"
        )


def run_weekly(url: str, as_of: str, actor: str = "system", batch_id: int | None = None) -> int:
    """Score the current batch with the active model. Asking again returns the finished run and shows it."""
    for _ in range(3):
        try:
            return _run_weekly(url, as_of, actor, batch_id)
        except ModelChanged:
            log.info("the active model changed while scoring; starting again")
    raise Conflict("the active model keeps changing; score again later")


def _still_active(c: sa.Connection, model_id: int) -> None:
    """Holds the model in place until this transaction ends, so a list is never shown from a model just rolled back."""
    q = "SELECT 1 FROM model_version WHERE id = :i AND status = 'active' FOR SHARE"
    if c.execute(sa.text(q), {"i": model_id}).scalar() is None:
        raise ModelChanged


def _run_weekly(url: str, as_of: str, actor: str, batch_id: int | None) -> int:
    with db.engine(url).connect() as c:
        batch = c.execute(sa.text("SELECT id, fingerprint FROM import_batch WHERE is_current")).first()
        model_id = c.execute(sa.text("SELECT id FROM model_version WHERE status = 'active'")).scalar()
        if batch is None:
            raise RuntimeError("no batch has been imported")
        if batch_id not in (None, batch.id):
            raise Conflict(f"batch {batch_id} was replaced by batch {batch.id} before it was scored")
        if model_id is None:
            raise RuntimeError("no approved model; a credit-risk lead must approve one first")
        done = _existing(c, batch.id, model_id, as_of)
        model = load_model(c, model_id)
    book = db.portfolio(url, batch.id)
    check_date(as_of, np.unique(book.p_recorded), book.due)
    if done is not None:
        with db.engine(url).begin() as c:
            _still_active(c, model_id)
            c.execute(sa.text("UPDATE scoring_run SET chosen_at = clock_timestamp() WHERE id = :i"), {"i": done})
            _remember(c, done)
            db.audit(c, actor, "score", f"run {done}", as_of=as_of, repeated=True)
    else:
        scored = score_day(book, model, to_day(as_of))
        done = _save(url, scored, batch.id, batch.fingerprint, model_id, model, as_of, actor)
    try:
        if found := monitor.check_run(url, done, book, model.info):
            log.warning("run %s has %s monitoring alerts; see the Monitoring page", done, found)
    except Exception as e:  # noqa: BLE001 - the list matters more; the page then says it was not checked
        log.error("run %s could not be monitored: %s", done, type(e).__name__, exc_info=True)
    return done


def _remember(c: sa.Connection, run_id: int) -> None:
    from mizan import adoption  # it needs `review`, which needs this module

    adoption.remember(c, run_id)


def _existing(c: sa.Connection, batch_id: int, model_id: int, as_of: str) -> int | None:
    return c.execute(
        sa.text(
            "SELECT id FROM scoring_run WHERE batch_id = :b AND model_version_id = :m AND as_of = CAST(:d AS date)"
        ),
        {"b": batch_id, "m": model_id, "d": as_of},
    ).scalar()


def _save(
    url: str, s: Scored, batch_id: int, fingerprint: str, model_id: int, model: Model, as_of: str, actor: str
) -> int:
    rows = s.rows
    metrics = {"rows": len(rows), "flagged": int(rows.flagged.sum()),
               "insufficient_history": int((rows.status != "scored").sum())}  # fmt: skip
    rec = runs.record("score", fingerprint, {"as_of": as_of, "threshold": model.threshold, "kind": model.kind},
                      metrics, _digest(rows), SEED)  # fmt: skip
    with db.engine(url).begin() as c:
        c.execute(sa.text("SELECT pg_advisory_xact_lock(7302)"))
        _still_active(c, model_id)
        if (done := _existing(c, batch_id, model_id, as_of)) is not None:
            return done
        run_id = int(
            c.execute(
                sa.text("INSERT INTO scoring_run (batch_id, model_version_id, as_of, run_record) "
                        "VALUES (:b, :m, CAST(:d AS date), CAST(:r AS jsonb)) RETURNING id"),
                {"b": batch_id, "m": model_id, "d": as_of, "r": json.dumps(rec)},
            ).scalar_one()
        )  # fmt: skip
        out = rows[["loan_id", "status", "score", "flagged", "outstanding"]].assign(run_id=run_id)
        db.copy_in(c, "loan_score", out)
        why = [
            (run_id, loan, i, r.code, r.sentence, r.period, json.dumps(r.evidence))
            for loan, rs in s.reasons.items() for i, r in enumerate(rs)
        ]  # fmt: skip
        if why:
            cols = ["run_id", "loan_id", "position", "code", "sentence", "period", "evidence"]
            db.copy_in(c, "reason", pd.DataFrame(why, columns=cols))
        _remember(c, run_id)
        db.audit(c, actor, "score", f"run {run_id}", as_of=as_of, **metrics)
        return run_id


def reproduce(url: str, run_id: int) -> bool:
    """Score a past run again from its stored batch and model, and compare every row (MLO-01)."""
    with db.engine(url).connect() as c:
        run = c.execute(
            sa.text("SELECT batch_id, model_version_id, as_of, run_record FROM scoring_run WHERE id = :i"),
            {"i": run_id},
        ).first()
        if run is None:
            raise ValueError(f"no run {run_id}")
        model = load_model(c, run.model_version_id)
        kept = c.execute(
            sa.text("SELECT loan_id, status, score, flagged::int FROM loan_score WHERE run_id = :i"), {"i": run_id}
        ).all()
    rows = score_day(db.portfolio(url, run.batch_id), model, to_day(run.as_of)).rows
    again = {(r.loan_id, r.status, r.score, r.flagged) for r in rows.itertuples()}
    return _digest(rows) == run.run_record["output_sha256"] and again == {tuple(k) for k in kept}


# ---------- queue ----------


def enqueue(c: sa.Connection, kind: str, payload: dict[str, Any]) -> int:
    q = sa.text("INSERT INTO job (kind, payload) VALUES (:k, CAST(:p AS jsonb)) RETURNING id")
    return int(c.execute(q, {"k": kind, "p": json.dumps(payload)}).scalar_one())


def run_pending(url: str) -> int:
    """Run queued jobs until none is left. The row lock is held while a job runs, so a crash returns it to the queue."""
    count = 0
    while True:
        with db.engine(url).begin() as c:
            job = c.execute(
                sa.text("SELECT id, kind, payload FROM job WHERE status = 'queued' ORDER BY id LIMIT 1 "
                        "FOR UPDATE SKIP LOCKED")
            ).first()  # fmt: skip
            if job is None:
                return count
            count += 1
            error = None
            try:
                if job.kind != "score":
                    raise ValueError(f"unknown job kind {job.kind}")
                run_weekly(url, job.payload["as_of"], job.payload.get("actor", "system"), job.payload.get("batch_id"))
            except Exception as e:  # noqa: BLE001 - one bad job must not stop the queue
                # Our own messages carry no loan data; anything else is named by type only (SEC-06).
                ours = isinstance(e, (RuntimeError, Conflict))
                error = str(e) if ours else type(e).__name__
                log.error("job %s failed: %s", job.id, error, exc_info=not ours)
            c.execute(
                sa.text("UPDATE job SET status = :s, error = :e, finished_at = clock_timestamp() WHERE id = :i"),
                {"s": "failed" if error else "done", "e": error, "i": job.id},
            )


def work_forever(url: str, pause: float = 5.0) -> None:
    while True:
        try:
            run_pending(url)
        except sa.exc.SQLAlchemyError as e:
            log.error("queue unavailable: %s", type(e).__name__, exc_info=True)
        time.sleep(pause)


def weekly_dates(as_of: str, weeks: int) -> list[str]:
    last = to_day(as_of)
    return [to_iso(last - 7 * i) for i in range(weeks - 1, -1, -1)]
