"""How the weekly list is used: which flags were reviewed and acted on, by month (RPT-04)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

import sqlalchemy as sa

from mizan import db, review
from mizan.evaluate import QUIET_DAYS
from mizan.ingest import BadInput

HERE = ZoneInfo("Africa/Addis_Ababa")
REVIEW_DAYS, ACT_DAYS = 7, 14
ACTIONS = ("contact_borrower", "prepare_restructuring")
UNSIGNED = {"reviewed": 0.7, "acted": 0.25}  # EVALS section 6: below these, stop and investigate


@dataclass
class Flag:
    loan_id: str
    district: str
    start: dt.datetime
    since: dt.datetime  # decisions from here on count: the loan can come onto the page before the next list is made
    reviewed: bool = False
    acted: bool = False


def remember(c: sa.Connection, run_id: int) -> None:
    """Keep what the list of this run holds, if it is the list now on screen."""
    run = review.latest_run(c)
    if run is None or run.id != run_id:
        return
    made = c.execute(sa.text("INSERT INTO list_made (run_id) VALUES (:r) RETURNING id"), {"r": run_id}).scalar_one()
    rows = [{"i": made, "l": f.loan_id, "d": f.district} for f in review.on_list(c, run)]
    if rows:
        c.execute(sa.text("INSERT INTO listed (list_id, loan_id, district) VALUES (:i, :l, :d)"), rows)


def set_targets(
    c: sa.Connection, username: str, reviewed: float, acted: float, signed_by: str, signed_on: dt.date
) -> dict[str, Any]:
    if signed_on > dt.datetime.now(HERE).date():
        raise BadInput("the date of signing is in the future")
    new = {"reviewed": reviewed, "acted": acted, "signed_by": signed_by, "signed_on": signed_on}
    q = (
        "INSERT INTO adoption_target (reviewed, acted, signed_by, signed_on, username) "
        "VALUES (:reviewed, :acted, :signed_by, :signed_on, :u)"
    )
    c.execute(sa.text(q), {**new, "u": username})
    said: dict[str, Any] = {**new, "signed_on": signed_on.isoformat()}
    db.audit(c, username, "set_targets", **said)
    return said


def _targets(c: sa.Connection) -> dict[str, Any]:
    q = "SELECT reviewed, acted, signed_by, signed_on, username FROM adoption_target ORDER BY id DESC LIMIT 1"
    t = c.execute(sa.text(q)).first()
    if t is None:
        return {**UNSIGNED, "signed_by": None, "signed_on": None, "set_by": None}
    return {"reviewed": t.reviewed, "acted": t.acted, "signed_by": t.signed_by, "signed_on": t.signed_on.isoformat(),
            "set_by": t.username}  # fmt: skip


def _day(t: dt.datetime) -> dt.date:
    return t.astimezone(HERE).date()


Decisions = dict[str, list[tuple[dt.datetime, str]]]


def _decisions(c: sa.Connection) -> Decisions:
    """Each loan's decisions. A correction speaks for the entry it corrects, at that entry's time."""
    rows = c.execute(sa.text("SELECT id, loan_id, decision, created_at, corrects_id FROM review_decision ORDER BY id"))
    first: dict[int, int] = {}
    entries: dict[int, list[Any]] = {}  # first entry: [loan, time, decision of the last correction]
    for d in rows:
        root = first[d.id] = first.get(d.corrects_id, d.id)
        if root == d.id:
            entries[root] = [d.loan_id, d.created_at, d.decision]
        else:
            entries[root][2] = d.decision
    by_loan: Decisions = {}
    for loan, at, decision in entries.values():
        by_loan.setdefault(loan, []).append((at, decision))
    return by_loan


def _flags(c: sa.Connection, decisions: Decisions) -> tuple[list[Any], list[Flag]]:
    """The counted lists, and every flag that started on one."""
    rows = c.execute(
        sa.text("SELECT m.id, m.made_at, m.baseline, r.as_of, l.loan_id, l.district FROM list_made m "
                "JOIN scoring_run r ON r.id = m.run_id LEFT JOIN listed l ON l.list_id = m.id ORDER BY m.made_at, m.id")
    )  # fmt: skip
    made: dict[int, Any] = {}
    loans: dict[int, dict[str, str]] = {}
    for x in rows:
        made[x.id] = x
        on = loans.setdefault(x.id, {})
        if x.loan_id is not None:
            on[x.loan_id] = x.district
    days: dict[dt.date, list[Any]] = {}
    seen: dict[str, dt.date] = {}
    since: dt.datetime | None = None
    for m in made.values():
        if m.baseline:
            seen.update(dict.fromkeys(loans[m.id], m.as_of))
            since = m.made_at
        else:
            days.setdefault(_day(m.made_at), []).append(m)
    counted, flags = [], []
    for same_day in days.values():
        last = same_day[-1]
        counted.append({"as_of": last.as_of.isoformat(), "made_at": last.made_at, "listed": len(loans[last.id])})
        shown = dict(loans[last.id])
        for m in same_day[:-1]:  # a review can take a loan off the list before it is made again
            for loan, district in loans[m.id].items():
                if any(m.made_at <= at <= last.made_at for at, _ in decisions.get(loan, [])):
                    shown.setdefault(loan, district)
        for loan, district in shown.items():
            before = seen.get(loan)
            if before is None or (last.as_of - before).days > QUIET_DAYS:  # as in `evaluate`
                start = next(m.made_at for m in same_day if loan in loans[m.id])
                flags.append(Flag(loan, district, start, since or same_day[0].made_at))
            seen[loan] = last.as_of
        since = last.made_at
    return counted, flags


def _judge(flags: list[Flag], decisions: Decisions) -> None:
    for f in flags:
        for at, decision in decisions.get(f.loan_id, []):
            if at >= f.since:
                f.reviewed |= at - f.start <= dt.timedelta(days=REVIEW_DAYS)
                f.acted |= decision in ACTIONS and at - f.start <= dt.timedelta(days=ACT_DAYS)


def _share(flags: Iterable[Flag], what: str, days: int, now: dt.datetime) -> dict[str, Any]:
    flags = list(flags)
    past = [f for f in flags if now - f.start > dt.timedelta(days=days)]
    done = sum(getattr(f, what) for f in past)
    return {"done": done, "of": len(past), "share": round(done / len(past), 4) if past else None,
            "waiting": len(flags) - len(past)}  # fmt: skip


def monthly(c: sa.Connection, month: str | None) -> dict[str, Any]:
    now = c.execute(sa.text("SELECT now()")).scalar_one()
    this_month = f"{_day(now):%Y-%m}"
    month = month or this_month
    if month > this_month:
        raise BadInput("this month has not begun")
    decisions = _decisions(c)
    lists, flags = _flags(c, decisions)
    _judge(flags, decisions)
    since = _day(lists[0]["made_at"]) if lists else None
    mine = [f for f in flags if f"{_day(f.start):%Y-%m}" == month]
    targets = _targets(c)

    def against(what: str, days: int) -> dict[str, Any]:
        s, target = _share(mine, what, days, now), targets[what]
        status = "not_known" if not s["of"] else "met" if s["done"] / s["of"] >= target else "below"
        return {"days": days, **s, "target": target, "status": status}

    first = dt.date.fromisoformat(f"{month}-01")
    after = (first + dt.timedelta(days=32)).replace(day=1)
    districts = [
        {"district": d, "flags": len(own), "reviewed": _share(own, "reviewed", REVIEW_DAYS, now),
         "acted": _share(own, "acted", ACT_DAYS, now)}
        for d in sorted({f.district for f in mine}) if (own := [f for f in mine if f.district == d])
    ]  # fmt: skip
    notes = []
    if targets["signed_by"] is None:
        notes.append("Nobody has signed targets yet. The figures are held against the levels at which the pilot plan "
                     "says to stop and investigate.")  # fmt: skip
    if since is None:
        notes.append("No list has been made since counting began.")
    elif f"{since:%Y-%m}" == month:
        notes.append(f"Counting began on {since:%-d %B %Y}. Loans flagged on the list shown before that are left out.")
    return {
        "month": month,
        "from": first.isoformat(),
        "to": (after - dt.timedelta(days=1)).isoformat(),
        "counted_since": since.isoformat() if since else None,
        "months": _months(since, _day(now)),
        "lists": [{**m, "made_at": m["made_at"].isoformat()} for m in lists if f"{_day(m['made_at']):%Y-%m}" == month],
        "flags": len(mine),
        "reviewed": against("reviewed", REVIEW_DAYS),
        "acted": against("acted", ACT_DAYS),
        "districts": districts,
        "targets": targets,
        "notes": notes,
    }  # fmt: skip


def _months(since: dt.date | None, today: dt.date) -> list[str]:
    if since is None:
        return []
    count = (today.year - since.year) * 12 + today.month - since.month + 1
    start = since.year * 12 + since.month - 1
    return [f"{(start + i) // 12}-{(start + i) % 12 + 1:02d}" for i in reversed(range(count))]
