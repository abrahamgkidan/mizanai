"""Shared definitions used by the scorer. These implement SPEC section 5 exactly."""
import numpy as np, pandas as pd

FAR = 10**7
TOL = 1.0            # ETB; shortfall below this counts as paid in full
HORIZON = 180        # days in which a flag must come true
PROBLEM_DPD = 90
WATCH_DPD = 30
day = lambda s: (pd.to_datetime(s) - pd.Timestamp("1970-01-01")).dt.days


class Book:
    """Loan x instalment matrices, so every as-of calculation is vectorised."""
    def __init__(self, path):
        r = lambda n: pd.read_csv(f"{path}/{n}.csv")
        self.loans, s, p, ev, w = (r(n) for n in ["loans", "schedule", "payments", "events", "watchlist"])
        self.ids = self.loans.loan_id.to_numpy(); self.row = {l: i for i, l in enumerate(self.ids)}
        n, m = len(self.ids), int(s.instalment_no.max())
        self.disb = day(self.loans.disbursed_at).to_numpy()
        new = lambda: np.full((n, m), FAR)
        self.D, self.P, self.R, self.S = new(), new(), new(), new()
        si, sj = s.loan_id.map(self.row).to_numpy(), s.instalment_no.to_numpy() - 1
        self.D[si, sj] = day(s.due_date)
        if len(p):
            p = p.merge(s, on=["loan_id", "instalment_no"])
            p["pd"], p["rd"] = day(p.paid_at), day(p.recorded_at)
            p = p.sort_values(["loan_id", "instalment_no", "pd", "rd"], kind="stable")
            k = p.groupby(["loan_id", "instalment_no"])
            p["cum"] = k.amount.cumsum(); p["rmax"] = k.rd.cummax()
            full = p[p.cum >= p.amount_due - TOL].groupby(["loan_id", "instalment_no"], as_index=False).first()
            i, j = full.loan_id.map(self.row).to_numpy(), full.instalment_no.to_numpy() - 1
            self.P[i, j], self.R[i, j] = full.pd, full.rmax
            part = p[p.cum < p.amount_due - TOL].groupby(["loan_id", "instalment_no"], as_index=False).first()
            i, j = part.loan_id.map(self.row).to_numpy(), part.instalment_no.to_numpy() - 1
            self.S[i, j] = part.rd
        self.E = np.full(n, FAR)
        if len(ev):
            e = ev.assign(d=day(ev.event_date)).groupby("loan_id").d.min()
            self.E[[self.row[l] for l in e.index]] = e.to_numpy()
        self.watch = w.assign(d=day(w.entered_at)) if len(w) else w.assign(d=[])
        self.last = np.where(self.D < FAR, self.D, -1).max(1)

    def facts(self, t):
        """Everything knowable on day t. Uses recorded_at, never paid_at alone, to decide visibility."""
        due = self.D <= t
        known = due & (self.R <= t)
        late = np.where(due, np.maximum(0, np.where(known, self.P, t) - self.D), 0)
        n = due.sum(1); m = self.D.shape[1]
        back = n[:, None] - np.arange(m)[None]                    # 1 = latest instalment due
        l3, l6 = (back >= 1) & (back <= 3), (back >= 1) & (back <= 6)
        avg = lambda k: (late * k).sum(1) / np.maximum(1, k.sum(1))
        open_ = due & ~known
        dpd = np.where(open_, t - self.D, 0).max(1)
        prev3 = (back >= 4) & (back <= 6)
        f = pd.DataFrame({
            "avg_days_late_last3": avg(l3), "avg_days_late_prev3": avg(prev3),
            "max_days_late_last6": (late * l6).max(1), "split_count_last6": ((self.S <= t) & l6).sum(1),
            "days_past_due": dpd, "instalments_due": n})
        f["lateness_change"] = f.avg_days_late_last3 - f.avg_days_late_prev3
        active = (self.disb <= t) & ((self.last > t) | open_.any(1)) & (self.E > t)
        f["eligible"] = active & (dpd < WATCH_DPD)
        return f

    def problems(self, end):
        """Per loan: due date of the first missed payment behind its first problem event (FAR if none)."""
        P = np.minimum(self.P, FAR)
        lateness = np.where(self.D < FAR, np.minimum(P, end) - self.D, 0)
        a = np.where(lateness >= PROBLEM_DPD, self.D, FAR).min(1)
        unpaid = (self.D <= self.E[:, None]) & (P > self.E[:, None])
        oldest = np.where(unpaid, self.D, FAR).min(1)
        b = np.where(self.E < FAR, np.where(oldest < FAR, oldest, self.E), FAR)
        return np.minimum(a, b)
