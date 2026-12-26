"""The audit log and its seal (SEC-05).

Each event is signed together with the event before it, and one row marks the end of the log. The key stays outside the
database, so whoever changes the log there cannot sign it again.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from typing import Any

import sqlalchemy as sa

LOCK = 7304
PAGE = 10_000

# One text per event, built by the database both when it is written and when it is checked.
# The schema is named, so that a function of the same name added by someone else is never called.
_TEXT = (
    "pg_catalog.jsonb_build_array({id}, "
    "pg_catalog.to_char({at} AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US BC'), {rest})::text"
)
_WRITTEN = _TEXT.format(id="CAST(:i AS bigint)", at="now()",
                        rest="CAST(:a AS text), CAST(:b AS text), CAST(:o AS text), CAST(:d AS jsonb)")  # fmt: skip
_STORED = _TEXT.format(id="id", at="at", rest="actor, action, object, detail")


def key() -> bytes:
    path = os.environ.get("MIZAN_AUDIT_KEY_FILE")
    value = (Path(path).read_text(encoding="utf-8") if path else os.environ.get("MIZAN_AUDIT_KEY", "")).strip()
    if len(value) < 32:
        raise RuntimeError("set MIZAN_AUDIT_KEY_FILE to a file with a key of at least 32 characters")
    return value.encode()


def _sign(k: bytes, *parts: Any) -> str:
    return hmac.new(k, json.dumps(parts).encode(), hashlib.sha256).hexdigest()


def _start(k: bytes) -> str:
    return _sign(k, "start")


def _mark(k: bytes) -> str:
    """Tells which key the log uses, without giving the key away."""
    return _sign(k, "key")[:16]


def check_key(c: sa.Connection) -> None:
    """Stop before anything is written with a key that is not this log's: such an event could never be made to fit."""
    mine = _mark(key())
    marks = c.execute(sa.text("SELECT key_mark FROM audit_head")).scalars().all()
    if marks and marks != [mine]:
        raise RuntimeError("the audit key is not the one this audit log was written with; put the right key file back")


def _read_head(c: sa.Connection, k: bytes) -> tuple[int, str] | None:
    """The last event's number and code, or None if the row is missing or was not written by us."""
    rows = c.execute(sa.text("SELECT last_id, last_mac, mac FROM audit_head")).all()
    if len(rows) != 1 or not hmac.compare_digest(rows[0].mac.encode(), _sign(k, "end", *rows[0][:2]).encode()):
        return None
    return rows[0].last_id, rows[0].last_mac


def _write_head(c: sa.Connection, k: bytes, last_id: int, last_mac: str) -> None:
    c.execute(
        sa.text("INSERT INTO audit_head (last_id, last_mac, mac, key_mark) VALUES (:i, :l, :m, :k) "
                "ON CONFLICT (one_row) DO UPDATE SET last_id = excluded.last_id, "
                "last_mac = excluded.last_mac, mac = excluded.mac"),
        {"i": last_id, "l": last_mac, "m": _sign(k, "end", last_id, last_mac), "k": _mark(k)},
    )  # fmt: skip


def record(c: sa.Connection, actor: str, action: str, obj: str = "", **detail: Any) -> None:
    """Add an event. Call it last in a transaction: other events wait until this one is committed."""
    k = key()
    c.execute(sa.text("SELECT pg_advisory_xact_lock(:n)"), {"n": LOCK})
    check_key(c)
    # After tampering the log goes on, so people can work, but this event must never fit: it marks the place.
    last, before = _read_head(c, k) or (0, "broken")
    top = c.execute(sa.text("SELECT coalesce(max(id), 0) FROM audit_event")).scalar_one()
    event = {"i": max(last, top) + 1, "a": actor, "b": action, "o": obj, "d": json.dumps(detail)}
    text = c.execute(sa.text(f"SELECT {_WRITTEN}"), event).scalar_one()  # noqa: S608  # nosec B608
    mac = _sign(k, before, text)
    c.execute(
        sa.text("INSERT INTO audit_event (id, actor, action, object, detail, mac) "
                "VALUES (:i, :a, :b, :o, CAST(:d AS jsonb), :m)"), {**event, "m": mac},
    )  # fmt: skip
    _write_head(c, k, event["i"], mac)


def _pages(c: sa.Connection) -> Any:
    last = None
    while True:
        q = f"SELECT id, mac, {_STORED} AS text FROM audit_event WHERE CAST(:l AS bigint) IS NULL OR id > :l ORDER BY id LIMIT :n"  # noqa: S608, E501  # nosec B608
        rows = c.execute(sa.text(q), {"l": last, "n": PAGE}).all()
        if not rows:
            return
        yield rows
        last = rows[-1].id


def seal_existing(c: sa.Connection) -> None:
    """Sign events from before the log had a seal. Used once, by the migration."""
    k = key()
    last, mac = 0, _start(k)
    for rows in _pages(c):
        ids, macs = [], []
        for r in rows:
            last, mac = r.id, _sign(k, mac, r.text)
            ids.append(last)
            macs.append(mac)
        q = "UPDATE audit_event e SET mac = x.mac FROM unnest(CAST(:i AS bigint[]), CAST(:m AS text[])) x(id, mac) WHERE e.id = x.id"  # noqa: E501
        c.execute(sa.text(q), {"i": ids, "m": macs})
    _write_head(c, k, last, mac)
    # If someone undoes the migration to have a changed log signed again, this event gives it away.
    events = c.execute(sa.text("SELECT count(*) FROM audit_event")).scalar_one()
    record(c, "command line", "audit_sealed", "audit log", earlier_events=events)


def verify(engine: sa.Engine, seal: str | None = None) -> dict[str, Any]:
    """Check every event, the end of the log and, if given, that an earlier seal still fits."""
    k = key()
    result: dict[str, Any] = {"ok": False, "events": 0, "seal": None, "problem": None}
    wanted = re.fullmatch(r"(\d{1,18})-([0-9a-f]{16})", seal.strip()) if seal is not None else None
    if seal is not None and not wanted:
        return {**result, "problem": "that is not a seal; a seal looks like 1204-9f3a5c0e77b1d2aa"}
    last, mac = 0, _start(k)
    fits = lambda: bool(wanted) and (last, mac[:16]) == (int(wanted[1]), wanted[2])  # type: ignore[index]  # noqa: E731
    found = fits()
    # One snapshot, so events added meanwhile do not look like tampering.
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c:
        try:
            check_key(c)
        except RuntimeError as e:
            return {**result, "problem": str(e)}
        head = _read_head(c, k)
        stored = c.execute(sa.text("SELECT count(*) FROM audit_event")).scalar_one()
        for rows in _pages(c):
            for r in rows:
                mac = _sign(k, mac, r.text)
                if not hmac.compare_digest(mac.encode(), r.mac.encode()):
                    problem = (
                        f"event {r.id} does not fit: it was changed or added, or an event just before it is missing"
                    )
                    return {**result, "problem": problem}
                last = r.id
                result["events"] += 1
                found = found or fits()
    if stored != result["events"]:
        return {**result, "problem": "two events have the same number: one of them was added"}
    if head != (last, mac):
        return {**result, "problem": "the end of the log does not fit: its newest events are missing or were changed"}
    if wanted and not found:
        return {**result, "problem": "the log is whole but does not contain that seal: it was rebuilt or put back to "
                                     "an older state, or the seal was copied wrongly"}  # fmt: skip
    return {**result, "ok": True, "seal": f"{last}-{mac[:16]}"}
