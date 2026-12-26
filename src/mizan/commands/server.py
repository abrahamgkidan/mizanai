"""Commands that use the database."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from mizan import db, jobs, logs, monitor, ops, security, trail
from mizan.commands.offline import add_data, iso_date, open_batch

ACTOR = "command line"


def register(sub: Any) -> None:
    p = sub.add_parser("db", help="database maintenance")
    s = p.add_subparsers(dest="action", required=True)
    s.add_parser("upgrade").set_defaults(run=lambda a: db.upgrade(db.url_from_env()))
    s = s.add_parser("restored", help="finish a restore; restore.sh runs this")
    s.add_argument("--file", required=True)
    s.set_defaults(run=db_restored)

    p = sub.add_parser("user", help="manage accounts")
    actions = p.add_subparsers(dest="action", required=True)
    s = actions.add_parser("block", help="close an account and end its sessions")
    s.add_argument("--username", required=True)
    s.set_defaults(run=user_block)
    s = actions.add_parser("create")
    s.add_argument("--username", required=True)
    s.add_argument("--role", required=True, choices=security.ROLES)
    s.add_argument("--district", nargs="*", default=[])
    s.add_argument("--password-stdin", action="store_true", required=True)
    s.set_defaults(run=user_create)

    p = sub.add_parser("import", help="load a batch into the database")
    add_data(p)
    p.add_argument("--defects", help="write the list of defective rows to this CSV file")
    p.set_defaults(run=import_batch)

    p = sub.add_parser("model", help="manage model versions")
    s = p.add_subparsers(dest="action", required=True).add_parser("register")
    s.add_argument("--model", required=True)
    s.add_argument("--report", help="report.json from `mizan report`")
    s.add_argument("--approve-as", metavar="USER", help="the credit-risk lead who approves the report")
    s.add_argument("--password-stdin", action="store_true", help="that lead's password, needed with --approve-as")
    s.set_defaults(run=model_register)

    p = sub.add_parser("weekly", help="score the current batch")
    p.add_argument("--as-of", required=True, type=iso_date)
    p.add_argument("--weeks", type=int, default=1)
    p.set_defaults(run=weekly)

    sub.add_parser("monitor", help="is the model still sound? exit 1 on an alert").set_defaults(run=monitoring)

    sub.add_parser("status", help="failed jobs, a stuck queue, old backups; exit 1 on an alert").set_defaults(
        run=status
    )

    p = sub.add_parser("job", help="queued work")
    s = p.add_subparsers(dest="action", required=True).add_parser("retry", help="run a failed job again")
    s.add_argument("--id", type=int, required=True)
    s.set_defaults(run=job_retry)

    p = sub.add_parser("reproduce", help="score a past run again and compare")
    p.add_argument("--run", dest="run_id", type=int, required=True)
    p.set_defaults(run=reproduce)

    p = sub.add_parser("audit", help="the audit log")
    s = p.add_subparsers(dest="action", required=True).add_parser("verify", help="check that nobody altered it")
    s.add_argument("--seal", help="a seal noted earlier, which the log must still contain")
    s.set_defaults(run=audit_verify)

    p = sub.add_parser("source-check", help="confirm that a source account cannot write")
    p.set_defaults(run=source_check)

    sub.add_parser("worker", help="run queued jobs").set_defaults(run=worker)
    p = sub.add_parser("serve", help="web server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--workers", type=int, default=1, help="processes; one can use only one processor")
    p.set_defaults(run=serve)


def user_create(a: argparse.Namespace) -> int:
    password = sys.stdin.readline().rstrip("\n")
    with db.engine(db.url_from_env()).begin() as c:
        try:
            security.create_user(c, a.username, password, a.role, a.district, ACTOR)
        except FileExistsError as e:
            raise ValueError(str(e)) from e
    print(f"created {a.username} ({a.role})")
    return 0


def user_block(a: argparse.Namespace) -> int:
    with db.engine(db.url_from_env()).begin() as c:
        security.block_user(c, a.username, ACTOR)
    print(f"blocked {a.username}")
    return 0


def import_batch(a: argparse.Namespace) -> int:
    batch = open_batch(a)
    if a.defects:
        with open(a.defects, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["table", "line", "codes"])
            w.writerows([r["table"], r["line"], " ".join(r["codes"])] for r in batch.report["rows"])
    batch_id, new = db.store_batch(db.url_from_env(), batch, ACTOR)
    batch.require_accepted()
    print(f"batch {batch_id}: {'imported' if new else 'already imported, nothing changed'}, "
          f"{batch.report['rows_defective']} of {batch.report['rows_total']} rows set aside")  # fmt: skip
    return 0


def _confirm_lead(url: str, username: str, password: str) -> None:
    """The approval is the lead's own act, so they sign in for it (MLO-04)."""
    with db.engine(url).begin() as c:  # committed in every case, so wrong passwords count towards the lock
        _, token = security.sign_in(c, username, password)
        user = security.user_for(c, token) if token else None
        if token:
            security.sign_out(c, token)
    if user is None or user.role != "risk_lead":
        raise ValueError("only an active credit-risk lead can approve a model, with their own password")


def model_register(a: argparse.Namespace) -> int:
    if a.approve_as and not a.password_stdin:
        raise ValueError("--approve-as needs --password-stdin and the lead's own password")
    url = db.url_from_env()
    report = json.loads(Path(a.report).read_text(encoding="utf-8")) if a.report else None
    model_id = jobs.register_model(url, a.model, report, ACTOR)
    if a.approve_as:
        _confirm_lead(url, a.approve_as, sys.stdin.readline().rstrip("\n"))
        with db.engine(url).begin() as c:
            q = sa.text("SELECT status FROM model_version WHERE id = :i")
            if c.execute(q, {"i": model_id}).scalar() != "active":  # approving twice changes nothing
                jobs.approve_model(c, model_id, a.approve_as)
    print(f"model {model_id}: {'active' if a.approve_as else 'waiting for approval'}")
    return 0


def weekly(a: argparse.Namespace) -> int:
    url = db.url_from_env()
    for day in jobs.weekly_dates(a.as_of, max(1, a.weeks)):
        print(f"{day}: run {jobs.run_weekly(url, day, ACTOR)}")
    return 0


def monitoring(a: argparse.Namespace) -> int:
    with db.engine(db.url_from_env()).connect() as c:
        found = monitor.latest(c)
    if found["as_of"] is None:
        print("nothing has been scored yet")
        return 1
    print(f"list of {found['as_of']}, model {found['model_id']}")
    for name in ("inputs", "scores", "freshness", "accuracy"):
        note = found[name]["note"]
        print(f"  {name}: {found[name]['status'].replace('_', ' ')}{f'. {note}' if note else ''}")
    for x in found["alerts"]:
        print(f"ALERT {x['check']}: {x['message']}")
    return 1 if found["alerts"] else 0


def status(a: argparse.Namespace) -> int:
    with db.engine(db.url_from_env()).connect() as c:
        found = ops.alerts(c)
    for x in found:
        again = f" Run it again with: job retry --id {x['job_id']}" if x["job_id"] else ""
        print(f"ALERT {x['kind']}: {x['message']}{again}")
    if not found:
        print("no failed jobs, and the backups are up to date")
    return 1 if found else 0


def job_retry(a: argparse.Namespace) -> int:
    with db.engine(db.url_from_env()).begin() as c:
        try:
            ops.retry(c, a.id, ACTOR)
        except LookupError as e:
            raise ValueError(str(e)) from None
    print(f"job {a.id} is queued again")
    return 0


def db_restored(a: argparse.Namespace) -> int:
    with db.engine(db.url_from_env()).begin() as c:
        ops.restored(c, a.file, ACTOR)
    return 0


def reproduce(a: argparse.Namespace) -> int:
    same = jobs.reproduce(db.url_from_env(), a.run_id)
    print(f"run {a.run_id}: {'identical' if same else 'DIFFERENT'}")
    return 0 if same else 1


def audit_verify(a: argparse.Namespace) -> int:
    found = trail.verify(db.engine(db.url_from_env()), a.seal)
    if not found["ok"]:
        print(f"ALTERED: {found['problem']}", file=sys.stderr)
        return 1
    print(f"{found['events']} events, nothing altered\nseal: {found['seal']}")
    return 0


def source_check(a: argparse.Namespace) -> int:
    from mizan import source

    source.assert_read_only(db.url_from_env())
    print("read-only")
    return 0


def _check_key() -> None:
    with db.engine(db.url_from_env()).connect() as c:
        trail.check_key(c)


def worker(a: argparse.Namespace) -> None:
    logs.setup()
    _check_key()
    jobs.work_forever(db.url_from_env())


def serve(a: argparse.Namespace) -> None:
    import uvicorn

    logs.setup()
    _check_key()  # stop now rather than at the first sign-in
    cert, key = os.environ.get("MIZAN_TLS_CERT") or None, os.environ.get("MIZAN_TLS_KEY") or None
    if bool(cert) != bool(key):
        raise RuntimeError("set both MIZAN_TLS_CERT and MIZAN_TLS_KEY, or neither")
    # Request paths hold loan numbers, so there is no access log; views are in the audit log instead.
    # A long import may keep a process from answering its parent, which must not take it for dead.
    uvicorn.run("mizan.commands.server:web_process", factory=True, workers=a.workers, timeout_worker_healthcheck=600,
                host=a.host, port=a.port, access_log=False, server_header=False, log_config=None,
                ssl_certfile=cert, ssl_keyfile=key)  # fmt: skip


def web_process() -> Any:
    from mizan.api import create_app

    logs.setup()
    url = db.url_from_env()
    db.warm_up(url)
    return create_app(url)
