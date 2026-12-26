"""What an administrator must look at, and running a failed job again (OPS-03, OPS-04)."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from mizan import db
from mizan.jobs import Conflict

WAIT_MINUTES = 15
BACKUP_HOURS = 20  # one is made every 12, and at most 24 hours of data may be lost

# A failure stops mattering once its date was scored from the current batch since, or its batch was replaced.
_FAILED = """
SELECT j.id, j.kind, j.payload->>'as_of' AS as_of, j.error, j.finished_at FROM job j
WHERE j.status = 'failed'
  AND (j.payload->>'batch_id' IS NULL
       OR EXISTS (SELECT 1 FROM import_batch b WHERE b.is_current AND b.id = (j.payload->>'batch_id')::bigint))
  AND NOT EXISTS (SELECT 1 FROM scoring_run s JOIN import_batch b ON b.id = s.batch_id AND b.is_current
                  WHERE s.as_of = (j.payload->>'as_of')::date AND s.chosen_at > j.finished_at)
ORDER BY j.id"""


def alerts(c: sa.Connection) -> list[dict[str, Any]]:
    found = [_alert("job", f"Scoring of {j.as_of} failed: {j.error.rstrip('.')}.", j.finished_at, j.id)
             for j in c.execute(sa.text(_FAILED))]  # fmt: skip
    q = sa.text("SELECT min(created_at) FROM job WHERE status = 'queued' HAVING min(created_at) < "
                "now() - make_interval(mins => :m)")  # fmt: skip
    if waiting := c.execute(q, {"m": WAIT_MINUTES}).scalar():
        text = f"A job has waited over {WAIT_MINUTES} minutes. The worker is stopped or keeps failing."
        found.append(_alert("queue", text, waiting))
    good = c.execute(
        sa.text("SELECT started_at, started_at < now() - make_interval(hours => :h) AS old FROM backup "
                "WHERE error IS NULL AND started_at <= now() ORDER BY started_at DESC LIMIT 1"), {"h": BACKUP_HOURS},
    ).first()  # fmt: skip
    last = c.execute(
        sa.text("SELECT error FROM backup WHERE started_at <= now() ORDER BY started_at DESC, id DESC LIMIT 1")
    ).scalar()
    said = []
    if good is None:
        said.append("There is no backup yet.")
    elif good.old:
        said.append(f"The last good backup is over {BACKUP_HOURS} hours old.")
    if last:
        said.append(f"The last backup failed: {last}.")
    if said:
        found.append(_alert("backup", " ".join(said), good.started_at if good else None))
    return found


def _alert(kind: str, message: str, since: Any, job_id: int | None = None) -> dict[str, Any]:
    return {"kind": kind, "message": message, "job_id": job_id, "since": since.isoformat() if since else None}


def retry(c: sa.Connection, job_id: int, username: str) -> dict[str, Any]:
    """Put a failed job back in the queue. The row lock lets only one of several callers through."""
    status = c.execute(sa.text("SELECT status FROM job WHERE id = :i FOR UPDATE"), {"i": job_id}).scalar()
    if status is None:
        raise LookupError("no such job")
    if status != "failed":
        raise Conflict("this job has not failed")
    if job_id not in [j.id for j in c.execute(sa.text(_FAILED))]:
        raise Conflict("this job is no longer needed: its date was scored since, or its batch was replaced")
    q = "UPDATE job SET status = 'queued', error = NULL, created_at = now(), finished_at = NULL WHERE id = :i"
    c.execute(sa.text(q), {"i": job_id})
    db.audit(c, username, "retry_job", f"job {job_id}")
    return {"id": job_id, "status": "queued"}


def restored(c: sa.Connection, file: str, username: str) -> None:
    """After a restore: a session that was ended since the backup must not come back."""
    c.execute(sa.text("DELETE FROM app_session"))
    db.audit(c, username, "restore_backup", file)
