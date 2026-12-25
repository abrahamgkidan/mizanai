"""Generate a synthetic loan book in the MizanAI data contract (SPEC section 6).

Synthetic data proves that the pipeline is correct. It does NOT prove that the
model will work on a real bank's loans.

  python generate_synthetic.py --out DIR --seed 1 [--loans 3000] [--dirty]
"""
import argparse, json, os
import numpy as np, pandas as pd

START, END = pd.Timestamp("2018-01-01"), pd.Timestamp("2025-12-31")
SECTORS = ["manufacturing", "agriculture", "agro_processing", "mining", "lease_finance", "sme"]
RISK = dict(zip(SECTORS, [1.0, 1.4, 1.1, 1.3, 0.9, 1.2]))


def generate(seed, n):
    g = np.random.default_rng(seed)
    loans, sched, pays, events, watch = [], [], [], [], []
    for k in range(n):
        lid = f"L{k:05d}"
        sector = SECTORS[g.integers(len(SECTORS))]
        step = 1 if g.random() < .6 else 3                       # monthly or quarterly
        disb = START + pd.Timedelta(days=int(g.integers(0, 2400)))
        grace = int(g.choice([0, 3, 6, 12], p=[.4, .3, .2, .1]))
        count = int(g.integers(24, 85)) // step
        principal = float(np.round(np.exp(g.normal(15.5, 1.1)), 2))
        inst = round(principal * 1.25 / count, 2)
        dues = [disb + pd.DateOffset(months=grace + step * (i + 1)) for i in range(count)]
        loans.append((lid, f"B{k:05d}", sector, f"D{g.integers(1, 25):02d}", "term" if g.random() < .7 else "project",
                      disb, principal, "ETB", step, count))
        sched += [(lid, i + 1, d, inst) for i, d in enumerate(dues)]

        # Behaviour: healthy, chronically late but sound, temporary stress, gradual decline, sudden shock
        w = RISK[sector]
        p = np.array([.50, .12, .14, .16 * w, .06 * w]); p /= p.sum()
        kind = g.choice(["healthy", "chronic", "stress", "gradual", "shock"], p=p)
        turn = int(g.integers(3, max(5, count)))
        ramp = int(g.integers(3, 9)) if step == 1 else int(g.integers(2, 5))
        peak, stress_len, chronic = g.uniform(12, 28), int(g.integers(2, 5)), g.uniform(5, 14)
        stop = None
        for i, d in enumerate(dues):
            if d > END: break
            late, split = max(0., g.normal(.5, 2)), g.random() < .03
            if g.random() < .03: late = g.uniform(5, 20)
            if kind == "chronic": late, split = max(0, g.normal(chronic, 4)), g.random() < .15
            if kind == "stress" and turn <= i < turn + stress_len:
                late, split = g.uniform(6, 24), g.random() < .4
                if g.random() < .12: late = g.uniform(31, 70)      # reaches the watch list, then cures
            if kind == "gradual" and i >= turn - ramp:
                if i >= turn: stop = i; break
                f = (i - (turn - ramp) + 1) / ramp
                late, split = max(0, peak * f + g.normal(0, 3)), g.random() < .15 + .5 * f
                late = min(late, 29)
            if kind == "shock" and i >= turn: stop = i; break
            paid = d + pd.Timedelta(days=int(round(late)))
            rows = [(paid, inst)]
            if split:
                a = round(inst * g.uniform(.4, .85), 2)
                rows = [(d + pd.Timedelta(days=int(late * g.uniform(0, .6))), a), (paid, round(inst - a, 2))]
            for q, a in rows:
                rec = q + pd.Timedelta(days=int(g.choice([0, 1, 2, 4], p=[.5, .3, .15, .05])))
                if rec <= END: pays.append((lid, i + 1, q, rec, a))
            if round(late) >= 30: watch.append((lid, d + pd.Timedelta(days=30 + int(g.integers(0, 6)))))
        if stop is not None:
            d = dues[stop]
            e = d + pd.Timedelta(days=30 + int(g.integers(0, 6)))
            if e <= END: watch.append((lid, e))
            r = g.random()
            if r < .35: events.append((lid, "restructured", d + pd.Timedelta(days=int(g.integers(45, 150)))))
            elif r < .6: events.append((lid, "written_off", d + pd.Timedelta(days=int(g.integers(365, 600)))))
    f = lambda rows, cols: pd.DataFrame(rows, columns=cols)
    ev = f(events, ["loan_id", "event_type", "event_date"])
    return {
        "loans": f(loans, ["loan_id", "borrower_id", "sector", "district", "product", "disbursed_at", "principal",
                            "currency", "frequency_months", "instalment_count"]),
        "schedule": f(sched, ["loan_id", "instalment_no", "due_date", "amount_due"]),
        "payments": f(pays, ["loan_id", "instalment_no", "paid_at", "recorded_at", "amount"]),
        "events": ev[ev.event_date <= END],
        "watchlist": f(watch, ["loan_id", "entered_at"]),
    }


def make_dirty(t, seed):
    """Inject known defects; return the manifest that `mizan validate` must reproduce."""
    g = np.random.default_rng(seed + 999)
    p = t["payments"].copy()
    ix = g.permutation(len(p))
    p.loc[ix[:40], "paid_at"] = pd.NaT
    p.loc[ix[40:65], "amount"] *= -1
    p.loc[ix[65:80], "loan_id"] = "UNKNOWN"
    p.loc[ix[80:92], "recorded_at"] = p.loc[ix[80:92], "paid_at"] - pd.Timedelta(days=9)
    t["payments"] = pd.concat([p, p.loc[ix[100:130]]], ignore_index=True)
    return {"MISSING_PAID_AT": 40, "NEGATIVE_AMOUNT": 25, "ORPHAN_LOAN": 15, "RECORDED_BEFORE_PAID": 12,
            "DUPLICATE_PAYMENT": 30}


def write(tables, out):
    os.makedirs(out, exist_ok=True)
    for k, v in tables.items(): v.to_csv(f"{out}/{k}.csv", index=False, date_format="%Y-%m-%d")


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--out", required=True); a.add_argument("--seed", type=int, default=1)
    a.add_argument("--loans", type=int, default=3000); a.add_argument("--dirty", action="store_true")
    a = a.parse_args()
    t = generate(a.seed, a.loans)
    if a.dirty:
        m = make_dirty(t, a.seed)
        write(t, a.out); json.dump(m, open(f"{a.out}.manifest.json", "w"), indent=1)   # kept outside the data folder
    else: write(t, a.out)
