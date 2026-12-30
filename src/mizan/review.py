"""What officers read and write: the weekly list, a loan's page, and decisions (REV-01 to REV-06)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import numpy as np
import sqlalchemy as sa

from mizan import db
from mizan.amharic import Wording
from mizan.asof import Portfolio
from mizan.dates import NEVER, to_day, to_iso
from mizan.jobs import Conflict
from mizan.security import User

DECISIONS = ("keep_watching", "contact_borrower", "prepare_restructuring", "not_a_concern")
ROW = ("loan_id", "sector", "district", "product", "outstanding", "currency")
DEFAULT_CAPACITY = 50
HIDE_DAYS = 30
RECENT = 12  # instalments drawn beside a loan on the list
HIDE_RISE = 0.15

# The run chosen last for each scoring date is the one that counts.
_CURRENT = "SELECT DISTINCT ON (as_of) id, batch_id, as_of FROM scoring_run ORDER BY as_of, chosen_at DESC, id DESC"

_SHOWN = f"WITH shown AS MATERIALIZED ({_CURRENT}) "

# When a loan's newest decision stops hiding it, or null if it does not hide it. Needs `s`, the loan's current score,
# and _SHOWN. Once a later list has shown the rise, the loan stays back even if its score then slips.
# The rise is rounded because 0.95 - 0.80 is a little under 0.15 in binary.
_HIDDEN = (
    "LEFT JOIN LATERAL (SELECT decision, run_id, created_at + make_interval(days => :hide_days) AS ends "
    "                   FROM review_decision WHERE loan_id = s.loan_id ORDER BY id DESC LIMIT 1) d ON true "
    "LEFT JOIN scoring_run dr ON dr.id = d.run_id "
    "LEFT JOIN loan_score b ON b.run_id = d.run_id AND b.loan_id = s.loan_id "
    "LEFT JOIN LATERAL (SELECT d.ends AS hidden_until WHERE s.flagged AND d.decision = 'not_a_concern' "
    "  AND d.ends > now() AND round((greatest(s.score, (SELECT max(m.score) FROM shown x JOIN loan_score m "
    "    ON m.run_id = x.id WHERE m.loan_id = s.loan_id AND x.as_of > dr.as_of)) - b.score)::numeric, 9) < :hide_rise"
    ") h ON true "
)
_HIDE = {"hide_days": HIDE_DAYS, "hide_rise": HIDE_RISE}


def capacity(c: sa.Connection) -> int:
    found = c.execute(sa.text("SELECT capacity FROM review_capacity ORDER BY id DESC LIMIT 1")).scalar()
    return DEFAULT_CAPACITY if found is None else int(found)


def set_capacity(c: sa.Connection, user: User, value: int) -> int:
    q = sa.text("INSERT INTO review_capacity (capacity, username) VALUES (:v, :u)")
    before = capacity(c)
    c.execute(q, {"v": value, "u": user.username})
    db.audit(c, user.username, "set_capacity", capacity=value, before=before)
    return value


def latest_run(c: sa.Connection) -> Any:
    q = sa.text("SELECT id, batch_id, as_of FROM scoring_run ORDER BY as_of DESC, chosen_at DESC, id DESC LIMIT 1")
    return c.execute(q).first()


def _whose(user: User | None) -> dict[str, Any]:
    whole = user is None or user.role != "officer"
    return {"all": whole, "districts": [] if user is None else list(user.districts)}


def _flagged(c: sa.Connection, run: Any, user: User | None) -> Any:
    return c.execute(
        sa.text(
            # The places are given out over the whole bank first, and only then narrowed to the user's districts.
            f"{_SHOWN} SELECT * FROM ("  # noqa: S608  # nosec B608
            "SELECT s.loan_id, l.sector, l.district, l.product, s.outstanding, l.currency, s.score, "
            "r.sentence AS main_reason, r.code AS main_code, coalesce(d.decision, 'none') AS decision_status, "
            "coalesce(a.records, 0) AS records_set_aside, h.hidden_until, dr.as_of AS decided_on, "
            "row_number() OVER (PARTITION BY h.hidden_until IS NULL "
            "                   ORDER BY s.score DESC, s.outstanding DESC, s.loan_id) AS place "
            "FROM loan_score s JOIN loan l ON l.batch_id = :batch AND l.loan_id = s.loan_id "
            "LEFT JOIN set_aside a ON a.batch_id = :batch AND a.loan_id = s.loan_id "
            "LEFT JOIN reason r ON r.run_id = s.run_id AND r.loan_id = s.loan_id AND r.position = 0 "
            f"{_HIDDEN} WHERE s.run_id = :run AND s.flagged) x "
            "WHERE :all OR district = ANY(:districts) ORDER BY place"
        ),
        {"run": run.id, "batch": run.batch_id, **_whose(user), **_HIDE},
    ).all()


def on_list(c: sa.Connection, run: Any) -> list[Any]:
    """The loans that the whole bank's list of this run holds now."""
    limit = capacity(c)
    return [f for f in _flagged(c, run, None) if f.hidden_until is None and f.place <= limit]


def worklist(
    c: sa.Connection, user: User, district: str | None, sector: str | None, product: str | None,
    decision_status: str | None,
) -> dict[str, Any]:  # fmt: skip
    limit = capacity(c)
    empty: dict[str, Any] = {
        "as_of": None,
        "total_flagged": 0,
        "capacity": limit,
        "left_off": 0,
        "items": [],
        "hidden": {"count": 0, "items": []},
        "insufficient_history": {"count": 0, "items": []},
        "progress": {"reviewed": 0, "of": 0},
    }
    run = latest_run(c)
    if run is None:
        return empty
    mine = {"run": run.id, "batch": run.batch_id, **_whose(user)}
    flagged = _flagged(c, run, user)
    listed = [f for f in flagged if f.hidden_until is None and f.place <= limit]
    weeks = _weeks_flagged(c, [f.loan_id for f in listed])
    say, inner = Wording(c), ("hidden_until", "place", "main_code", "decided_on")
    items = [{"rank": i, **{k: v for k, v in f._mapping.items() if k not in inner},
              "main_reason_amharic": say.reason(f.main_code, f.main_reason),
              "weeks_flagged": weeks[f.loan_id][0],
              "reviewed": _reviewed(f, weeks[f.loan_id][1])} for i, f in enumerate(listed, 1)]  # fmt: skip
    # A loan dismissed against this very list was reviewed too, although it has left the list since.
    done, gone = (
        sum(x["reviewed"] for x in items),
        sum(f.hidden_until is not None and f.decided_on == run.as_of for f in flagged),
    )
    want = {"district": district, "sector": sector, "product": product}

    def keep(x: Any) -> bool:
        return all(v is None or x[k] == v for k, v in want.items())

    kept = [x for x in items if keep(x) and decision_status in (None, x["decision_status"])]
    recent = _recent(c, run, [x["loan_id"] for x in kept])
    hidden = [
        {**{k: f._mapping[k] for k in (*ROW, "score")}, "hidden_until": f.hidden_until.isoformat()}
        for f in flagged if f.hidden_until is not None
    ]  # fmt: skip
    dismissed = [x for x in hidden if keep(x)]
    short = c.execute(
        sa.text(
            "SELECT s.loan_id, l.sector, l.district, l.product, s.outstanding, l.currency "
            "FROM loan_score s JOIN loan l ON l.batch_id = :batch AND l.loan_id = s.loan_id "
            "WHERE s.run_id = :run AND s.status = 'insufficient_history' "
            "AND (:all OR l.district = ANY(:districts)) ORDER BY s.loan_id"
        ),
        mine,
    ).all()
    unknown = [dict(x._mapping) for x in short if keep(x._mapping)]
    return {
        "as_of": run.as_of.isoformat(),
        "total_flagged": len(flagged),
        "capacity": limit,
        "left_off": len(flagged) - len(items) - len(hidden),
        "items": [{**x, "recent": recent[x["loan_id"]]} for x in kept],
        "hidden": {"count": len(dismissed), "items": dismissed},
        "insufficient_history": {"count": len(unknown), "items": unknown},
        "progress": {"reviewed": done + gone, "of": len(items) + gone},
    }


def _recent(c: sa.Connection, run: Any, loans: list[str]) -> dict[str, list[dict[str, Any]]]:
    """The last instalments of each loan to fall due, oldest first, with the same days late as on the loan's page."""
    if not loans:
        return {}
    book, day = Portfolio(db.load_tables(c, run.batch_id, loans)), to_day(run.as_of)
    paid = book.position(day).paid
    late = np.maximum(0, np.where(paid < NEVER, paid, day) - book.due)
    first = np.searchsorted(book.loan, np.arange(book.n + 1))
    out = {}
    for i, loan in enumerate(book.ids):
        last = first[i] + np.flatnonzero(book.due[first[i] : first[i + 1]] <= day)[-RECENT:]
        out[loan] = [{"days_late": int(late[j]), "paid": bool(paid[j] < NEVER)} for j in last]
    return out


def _reviewed(f: Any, since: dt.date) -> bool:
    """Whether the newest decision answers the flag as it stands. A listed loan that was dismissed has come back."""
    return f.decided_on is not None and f.decided_on >= since and f.decision_status != "not_a_concern"


def _weeks_flagged(c: sa.Connection, loans: list[str]) -> dict[str, tuple[int, dt.date]]:
    """Consecutive scoring dates, counting back from the latest, on which each loan was flagged, and the first."""
    if not loans:
        return {}
    lists = c.execute(sa.text(f"SELECT id, as_of FROM ({_CURRENT}) x ORDER BY as_of DESC")).all()  # noqa: S608  # nosec B608
    order = [r.id for r in lists]
    seen: dict[str, set[int]] = {}
    q = sa.text("SELECT loan_id, run_id FROM loan_score WHERE flagged AND loan_id = ANY(:l) AND run_id = ANY(:r)")
    for loan, run in c.execute(q, {"l": loans, "r": order}):
        seen.setdefault(loan, set()).add(run)
    out = {}
    for loan in loans:
        gap = next((i for i, run in enumerate(order) if run not in seen[loan]), len(order))
        out[loan] = gap, lists[gap - 1].as_of
    return out


def find_loan(c: sa.Connection, user: User, loan_id: str) -> tuple[Any, Any]:
    """The loan and the latest run. A loan in another district is reported as not found, so nothing is revealed."""
    run = latest_run(c)
    loan = None
    if run is not None:
        q = sa.text("SELECT * FROM loan WHERE batch_id = :b AND loan_id = :l")
        loan = c.execute(q, {"b": run.batch_id, "l": loan_id}).first()
    if loan is None or not user.sees(loan.district):
        raise LookupError("no such loan")
    return loan, run


def loan_page(c: sa.Connection, user: User, loan_id: str) -> dict[str, Any]:
    loan, run = find_loan(c, user, loan_id)
    book = Portfolio(db.load_tables(c, run.batch_id, [loan_id]))
    day = to_day(run.as_of)
    facts = book.facts(day).iloc[0]
    key = {"r": run.id, "l": loan_id}
    q = sa.text(f"{_SHOWN} SELECT s.status, s.score, s.flagged, h.hidden_until "  # noqa: S608  # nosec B608
                f"FROM loan_score s {_HIDDEN} WHERE s.run_id = :r AND s.loan_id = :l")  # fmt: skip
    s = c.execute(q, {**key, **_HIDE}).first()
    reasons = c.execute(
        sa.text("SELECT code, sentence, period, evidence FROM reason WHERE run_id = :r AND loan_id = :l "
                "ORDER BY position"), key,
    ).all()  # fmt: skip
    say = Wording(c)
    history = c.execute(
        sa.text(f"SELECT x.as_of, s.score, s.status, s.flagged FROM ({_CURRENT}) x "  # noqa: S608  # nosec B608
                "JOIN loan_score s ON s.run_id = x.id WHERE s.loan_id = :l ORDER BY x.as_of"), key,
    ).all()  # fmt: skip
    q = sa.text("SELECT records FROM set_aside WHERE batch_id = :b AND loan_id = :l")
    left_out = c.execute(q, {"b": run.batch_id, "l": loan_id}).scalar() or 0
    status = s.status if s else "not_eligible"
    shown = lambda x: x.score if x.status == "scored" else None  # noqa: E731
    fields = ("loan_id", "borrower_id", "sector", "district", "product", "principal", "currency", "frequency_months",
              "instalment_count")  # fmt: skip
    return {
        "loan": {**{k: getattr(loan, k) for k in fields}, "disbursed_at": loan.disbursed_at.isoformat(),
                 "outstanding": float(facts.outstanding)},
        "as_of": run.as_of.isoformat(),
        "run_id": run.id,
        "status": status,
        "score": shown(s) if s else None,
        "flagged": bool(s and s.flagged),
        "reasons": [{**r._mapping, "amharic": say.reason(r.code, r.sentence), "period_amharic": say.period(r.period)}
                    for r in reasons],
        "records_set_aside": left_out,
        "hidden_until": s.hidden_until.isoformat() if s and s.hidden_until else None,
        "timeline": _timeline(book, day),
        "score_history": [{"as_of": h.as_of.isoformat(), "score": shown(h), "status": h.status, "flagged": h.flagged}
                          for h in history],
        "decisions": decisions(c, loan_id),
    }  # fmt: skip


def _timeline(book: Portfolio, day: int) -> list[dict[str, Any]]:
    pos = book.position(day)
    out = []
    for i in range(len(book.due)):
        due, paid, got = int(book.due[i]), int(pos.paid[i]), float(pos.amount[i])
        is_paid = paid < NEVER
        state = "paid" if is_paid else "upcoming" if due > day and got == 0 else "part_paid" if got > 0 else "unpaid"
        late = max(0, (paid if is_paid else day) - due) if due <= day or is_paid else None
        out.append({
            "instalment_no": int(book.number[i]), "due_date": to_iso(due), "amount_due": float(book.owed[i]),
            "paid_in_full_at": to_iso(paid) if is_paid else None, "amount_paid": float(np.round(got, 2)),
            "days_late": late, "state": state,
        })  # fmt: skip
    return out


def decisions(c: sa.Connection, loan_id: str) -> list[dict[str, Any]]:
    q = sa.text("SELECT id, decision, note, username, created_at, corrects_id FROM review_decision "
                "WHERE loan_id = :l ORDER BY id DESC")  # fmt: skip
    return [_entry(r) for r in c.execute(q, {"l": loan_id})]


def _entry(r: Any) -> dict[str, Any]:
    return {"id": r.id, "decision": r.decision, "note": r.note, "user": r.username,
            "created_at": r.created_at.isoformat(), "corrects_id": r.corrects_id}  # fmt: skip


def decide(
    c: sa.Connection, user: User, loan_id: str, decision: str, note: str, corrects_id: int | None, run_id: int | None
) -> dict[str, Any]:
    _, run = find_loan(c, user, loan_id)
    if run_id not in (None, run.id):
        raise Conflict("this loan was scored again after you opened it; reload the page and check it before deciding")
    if corrects_id is not None:
        q = sa.text("SELECT 1 FROM review_decision WHERE id = :i AND loan_id = :l")
        if not c.execute(q, {"i": corrects_id, "l": loan_id}).scalar():
            raise ValueError("the corrected entry does not belong to this loan")
    row = c.execute(
        sa.text(
            "INSERT INTO review_decision (loan_id, run_id, decision, note, username, corrects_id) "
            "VALUES (:l, :r, :d, :n, :u, :c) RETURNING id, decision, note, username, created_at, corrects_id"
        ),
        {"l": loan_id, "r": run.id, "d": decision, "n": note, "u": user.username, "c": corrects_id},
    ).one()
    db.audit(c, user.username, "decision", loan_id, decision=decision, entry=row.id)
    return _entry(row)
