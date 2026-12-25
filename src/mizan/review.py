"""What officers read and write: the weekly list, a loan's page, and decisions (REV-01 to REV-04)."""

from __future__ import annotations

from typing import Any

import numpy as np
import sqlalchemy as sa

from mizan import db
from mizan.asof import Portfolio
from mizan.dates import NEVER, to_day, to_iso
from mizan.security import User

DECISIONS = ("keep_watching", "contact_borrower", "prepare_restructuring", "not_a_concern")

# The run chosen last for each scoring date is the one that counts.
_CURRENT = "SELECT DISTINCT ON (as_of) id, batch_id, as_of FROM scoring_run ORDER BY as_of, chosen_at DESC, id DESC"


def latest_run(c: sa.Connection) -> Any:
    q = sa.text("SELECT id, batch_id, as_of FROM scoring_run ORDER BY as_of DESC, chosen_at DESC, id DESC LIMIT 1")
    return c.execute(q).first()


def worklist(
    c: sa.Connection, user: User, district: str | None, sector: str | None, product: str | None,
    decision_status: str | None,
) -> dict[str, Any]:  # fmt: skip
    empty: dict[str, Any] = {
        "as_of": None,
        "total_flagged": 0,
        "items": [],
        "insufficient_history": {"count": 0, "items": []},
    }
    run = latest_run(c)
    if run is None:
        return empty
    mine = {"run": run.id, "batch": run.batch_id, "all": user.role != "officer", "districts": list(user.districts)}
    flagged = c.execute(
        sa.text(
            "SELECT s.loan_id, l.sector, l.district, l.product, s.outstanding, l.currency, s.score, "
            "r.sentence AS main_reason, coalesce(d.decision, 'none') AS decision_status, "
            "coalesce(a.records, 0) AS records_set_aside "
            "FROM loan_score s JOIN loan l ON l.batch_id = :batch AND l.loan_id = s.loan_id "
            "LEFT JOIN set_aside a ON a.batch_id = :batch AND a.loan_id = s.loan_id "
            "LEFT JOIN reason r ON r.run_id = s.run_id AND r.loan_id = s.loan_id AND r.position = 0 "
            "LEFT JOIN LATERAL (SELECT decision FROM review_decision d WHERE d.loan_id = s.loan_id "
            "                   ORDER BY id DESC LIMIT 1) d ON true "
            "WHERE s.run_id = :run AND s.flagged AND (:all OR l.district = ANY(:districts)) "
            "ORDER BY s.score DESC, s.outstanding DESC, s.loan_id"
        ),
        mine,
    ).all()
    weeks = _weeks_flagged(c, [f.loan_id for f in flagged])
    items = [{"rank": i, **f._mapping, "weeks_flagged": weeks[f.loan_id]} for i, f in enumerate(flagged, 1)]
    want = {"district": district, "sector": sector, "product": product}

    def keep(x: Any) -> bool:
        return all(v is None or x[k] == v for k, v in want.items())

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
        "total_flagged": len(items),
        "items": [x for x in items if keep(x) and decision_status in (None, x["decision_status"])],
        "insufficient_history": {"count": len(unknown), "items": unknown},
    }


def _weeks_flagged(c: sa.Connection, loans: list[str]) -> dict[str, int]:
    """Consecutive scoring dates, counting back from the latest, on which each loan was flagged."""
    if not loans:
        return {}
    order = [r.id for r in c.execute(sa.text(f"SELECT id FROM ({_CURRENT}) x ORDER BY as_of DESC"))]  # noqa: S608  # nosec B608
    seen: dict[str, set[int]] = {}
    q = sa.text("SELECT loan_id, run_id FROM loan_score WHERE flagged AND loan_id = ANY(:l) AND run_id = ANY(:r)")
    for loan, run in c.execute(q, {"l": loans, "r": order}):
        seen.setdefault(loan, set()).add(run)
    out = {}
    for loan in loans:
        gap = next((i for i, run in enumerate(order) if run not in seen[loan]), len(order))
        out[loan] = gap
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
    book = Portfolio(db.load_tables(c, run.batch_id, loan_id))
    day = to_day(run.as_of)
    facts = book.facts(day).iloc[0]
    key = {"r": run.id, "l": loan_id}
    q = sa.text("SELECT status, score, flagged FROM loan_score WHERE run_id = :r AND loan_id = :l")
    s = c.execute(q, key).first()
    reasons = c.execute(
        sa.text("SELECT code, sentence, period, evidence FROM reason WHERE run_id = :r AND loan_id = :l "
                "ORDER BY position"), key,
    ).all()  # fmt: skip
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
        "status": status,
        "score": shown(s) if s else None,
        "flagged": bool(s and s.flagged),
        "reasons": [dict(r._mapping) for r in reasons],
        "records_set_aside": left_out,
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
    c: sa.Connection, user: User, loan_id: str, decision: str, note: str, corrects_id: int | None
) -> dict[str, Any]:
    _, run = find_loan(c, user, loan_id)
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
