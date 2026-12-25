"""What was knowable about each loan on a given day (SPEC section 5).

Every calculation starts from the payments *recorded* by that day and works forward. Nothing is computed on the
full history and then filtered, so a later record cannot reach back into an earlier score.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from mizan.dates import NEVER

PAID_TOLERANCE = 1.0  # ETB short of the amount due and still counted as paid in full
WATCH_DAYS = 30
PROBLEM_DAYS = 90
MIN_INSTALMENTS = 3
# A split is quoted to an officer only when its records are at least this old, because the other part of the
# payment may still be on its way into the bank's system and would change the count.
SETTLE_DAYS = 7

METRICS = (
    "avg_days_late_last3", "avg_days_late_prev3", "lateness_change", "max_days_late_last6", "split_count_last6",
    "days_past_due",
)  # fmt: skip


@dataclass(frozen=True)
class Position:
    """State of every instalment, given the payments recorded by one day."""

    paid: np.ndarray  # day paid in full, or NEVER
    split: np.ndarray  # an instalment was received partly, or in more than one part
    unsettled: np.ndarray  # the split rests on a payment recorded within SETTLE_DAYS
    amount: np.ndarray  # total received


class Portfolio:
    """A loan book in arrays. Instalments are ordered by loan, then number."""

    def __init__(self, tables: dict[str, pd.DataFrame]):
        self.loans = tables["loans"].sort_values("loan_id", kind="stable").reset_index(drop=True)
        self.ids = self.loans.loan_id.to_numpy()
        index = pd.Index(self.ids)
        self.n = len(self.ids)
        self.disbursed = self.loans.disbursed_at.to_numpy(dtype=np.int64)

        s = tables["schedule"].sort_values(["loan_id", "instalment_no"], kind="stable").reset_index(drop=True)
        self.number = s.instalment_no.to_numpy(dtype=np.int64)
        self.loan = index.get_indexer(pd.Index(s.loan_id))
        self.due = s.due_date.to_numpy(dtype=np.int64)
        self.owed = s.amount_due.to_numpy(dtype=float)
        self.last_due = np.full(self.n, -1, dtype=np.int64)
        np.maximum.at(self.last_due, self.loan, self.due)
        self.contract_total = np.bincount(self.loan, self.owed, self.n)

        p = tables["payments"]
        slot = pd.MultiIndex.from_arrays([s.loan_id, s.instalment_no])
        at = slot.get_indexer(pd.MultiIndex.from_arrays([p.loan_id, p.instalment_no])) if len(p) else np.array([], int)
        order = np.lexsort((p.recorded_at, p.paid_at, at))
        self.p_slot = at[order].astype(np.int64)
        self.p_paid = p.paid_at.to_numpy(dtype=np.int64)[order]
        self.p_recorded = p.recorded_at.to_numpy(dtype=np.int64)[order]
        self.p_amount = p.amount.to_numpy(dtype=float)[order]

        self.event = np.full(self.n, NEVER, dtype=np.int64)
        e = tables["events"]
        np.minimum.at(self.event, index.get_indexer(pd.Index(e.loan_id)), e.event_date.to_numpy(dtype=np.int64))
        w = tables["watchlist"]
        self.w_loan = index.get_indexer(pd.Index(w.loan_id))
        self.w_day = w.entered_at.to_numpy(dtype=np.int64)

    def position(self, day: int) -> Position:
        seen = self.p_recorded <= day
        slot, paid, rec, amount = (a[seen] for a in (self.p_slot, self.p_paid, self.p_recorded, self.p_amount))
        m = len(self.due)
        paid_full, split, unsettled = np.full(m, NEVER, dtype=np.int64), np.zeros(m, bool), np.zeros(m, bool)
        total = np.bincount(slot, amount, m) if len(slot) else np.zeros(m)
        if len(slot):
            start = np.flatnonzero(np.r_[True, slot[1:] != slot[:-1]])
            run = np.cumsum(amount)
            before = np.repeat(run[start] - amount[start], np.diff(np.r_[start, len(slot)]))
            enough = run - before >= self.owed[slot] - PAID_TOLERANCE
            # reversed, so that the earliest qualifying payment is written last and stays
            f = np.flatnonzero(enough)[::-1]
            paid_full[slot[f]] = paid[f]
            split[slot[~enough]] = True
            unsettled[slot[rec > day - SETTLE_DAYS]] = True
            unsettled &= split
        return Position(paid_full, split, unsettled, total)

    def facts(self, day: int) -> pd.DataFrame:
        """One row per loan. The six public metrics follow the definitions in SPEC section 7."""
        pos = self.position(day)
        due = self.due <= day
        n_due = np.bincount(self.loan[due], minlength=self.n)
        # An unpaid instalment counts as late up to the scoring date.
        late = np.where(due, np.maximum(0, np.minimum(pos.paid, day) - self.due), 0).astype(float)
        unpaid = due & (pos.paid == NEVER)

        # 1 = the latest instalment due
        first = np.searchsorted(self.loan, np.arange(self.n))
        nth = np.arange(len(self.due)) - first[self.loan]
        back = np.where(due, n_due[self.loan] - nth, 0)

        def add(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
            return np.bincount(self.loan[mask], values[mask], self.n)

        def mean(mask: np.ndarray) -> np.ndarray:
            return add(late, mask) / np.maximum(1, np.bincount(self.loan[mask], minlength=self.n))

        def biggest(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
            out = np.zeros(self.n)
            np.maximum.at(out, self.loan[mask], values[mask])
            return out

        last3, prev3, last6 = (back >= 1) & (back <= 3), (back >= 4) & (back <= 6), (back >= 1) & (back <= 6)
        f = pd.DataFrame({"loan_id": self.ids})
        f["instalments_due"] = n_due
        f["avg_days_late_last3"] = mean(last3)
        f["avg_days_late_prev3"] = mean(prev3)
        f["lateness_change"] = f.avg_days_late_last3 - f.avg_days_late_prev3
        f["max_days_late_last6"] = biggest(late, last6)
        f["split_count_last6"] = np.bincount(self.loan[last6 & pos.split], minlength=self.n)
        f["days_past_due"] = biggest((day - self.due).astype(float), unpaid)

        # Used by the model and the wording, not quoted as evidence
        f["days_late_last1"] = biggest(late, back == 1)
        f["days_late_last2"] = biggest(late, back == 2)
        f["avg_days_late_all"] = mean(due)
        f["share_late_last6"] = add((late > 3).astype(float), last6) / np.maximum(1, np.minimum(6, n_due))
        f["days_since_due"] = np.where(n_due > 0, day - np.where(n_due > 0, self._latest_due(due), day), 0)
        f["unpaid_last3"] = np.bincount(self.loan[last3 & unpaid], minlength=self.n)
        f["split_unsettled"] = np.bincount(self.loan[last6 & pos.unsettled], minlength=self.n) > 0
        f["outstanding"] = np.maximum(0, self.contract_total - np.bincount(self.loan, pos.amount, self.n))
        f["frequency_months"] = self.loans.frequency_months.to_numpy()
        for c in ("sector", "product"):
            f[c] = self.loans[c].to_numpy()

        open_now = np.bincount(self.loan[unpaid], minlength=self.n) > 0
        active = (self.disbursed <= day) & ((self.last_due > day) | open_now) & (self.event > day)
        f["eligible"] = active & (f.days_past_due.to_numpy() < WATCH_DAYS)
        f["enough_history"] = n_due >= MIN_INSTALMENTS
        return f

    def _latest_due(self, due: np.ndarray) -> np.ndarray:
        out = np.full(self.n, -1, dtype=np.int64)
        np.maximum.at(out, self.loan[due], self.due[due])
        return out

    def periods(self, day: int, loan: int) -> dict[str, tuple[int, int]]:
        """First and last due date of the instalments each metric covers."""
        dues = np.sort(self.due[(self.loan == loan) & (self.due <= day)])
        parts = {"last3": dues[-3:], "prev3": dues[-6:-3], "last6": dues[-6:]}
        return {k: (int(v[0]), int(v[-1])) for k, v in parts.items() if len(v)}

    def first_missed(self, end: int) -> np.ndarray:
        """Due date of the first missed payment behind each loan's first problem event, as recorded by `end`.

        NEVER where the loan has had no problem. This looks at outcomes, so it is for training labels and
        back-test results only and is never an input to a score.
        """
        paid = self.position(end).paid
        known = self.due <= end
        ninety = known & (np.minimum(paid, end) - self.due >= PROBLEM_DAYS)
        out = np.full(self.n, NEVER, dtype=np.int64)
        np.minimum.at(out, self.loan[ninety], self.due[ninety])

        event = np.where(self.event <= end, self.event, NEVER)
        open_at_event = (self.due <= event[self.loan]) & (paid > event[self.loan]) & (event[self.loan] < NEVER)
        behind = np.full(self.n, NEVER, dtype=np.int64)
        np.minimum.at(behind, self.loan[open_at_event], self.due[open_at_event])
        behind = np.where(event < NEVER, np.where(behind < NEVER, behind, event), NEVER)
        return np.minimum(out, behind)
