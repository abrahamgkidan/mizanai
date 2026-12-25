"""Run the black-box evals against any system that implements the MizanAI command contract (SPEC section 7).

  python run_evals.py --train "mizan train --data {data} --cutoff {cutoff} --model {model}" \
      --backtest "mizan backtest --data {data} --from {start} --to {end} --model {model} --out {out}" \
      --validate "mizan validate --data {data} --report {out}" --seeds 1 2 3 --report report.json

Exit code 0 means every gate passed. Without --validate, E-DATA-01 is reported as not run and the gate fails.
"""
import argparse, json, os, subprocess, sys, tempfile
import numpy as np, pandas as pd, yaml
from sklearn.metrics import average_precision_score
import generate_synthetic as G
from common import Book, HORIZON, FAR

HERE = os.path.dirname(os.path.abspath(__file__))
CUT, S, E, DATA_END = "2023-12-31", "2024-01-01", "2025-03-31", "2025-12-31"
MID = "2024-08-30"
o = lambda s: (pd.Timestamp(s) - pd.Timestamp("1970-01-01")).days


def truncate(src, dst, cut):
    """What the bank's systems would have contained on `cut`."""
    os.makedirs(dst, exist_ok=True); r = lambda n: pd.read_csv(f"{src}/{n}.csv")
    l = r("loans"); l = l[l.disbursed_at <= cut]; l.to_csv(f"{dst}/loans.csv", index=False)
    for n, c in [("schedule", None), ("payments", "recorded_at"), ("events", "event_date"), ("watchlist", "entered_at")]:
        x = r(n); x = x[x.loan_id.isin(l.loan_id)]
        (x if c is None else x[x[c] <= cut]).to_csv(f"{dst}/{n}.csv", index=False)


def score(book, pred):
    """Business metrics. Definitions are in EVALS.md."""
    y = book.problems(o(DATA_END)); s, e = o(S), o(E)
    pred = pred.assign(t=(pd.to_datetime(pred.as_of) - pd.Timestamp("1970-01-01")).dt.days, i=pred.loan_id.map(book.row))
    fl = pred[pred.flagged == 1].sort_values(["i", "t"])
    gap = fl.groupby("i").t.diff(); ep = fl[gap.isna() | (gap > 90)]           # one alert per 90-day run of flags
    lead = y[ep.i] - ep.t.to_numpy(); right = (lead > -30) & (lead <= HORIZON)
    # Denominator: problem loans that could have been flagged at least 30 days before the miss
    can = pred[pred.status == "scored"].groupby("i").t.min()
    cand = [i for i in np.where((y >= s + 30) & (y <= e))[0] if can.get(i, FAR) <= y[i] - 30]
    by = {i: g.t.to_numpy() for i, g in fl.groupby("i")}
    wl = {i: g.to_numpy() for i, g in book.watch.assign(i=book.watch.loan_id.map(book.row)).groupby("i").d}
    first, wlead = [], []
    for i in cand:
        t = by.get(i, np.array([])); t = t[(t >= y[i] - HORIZON) & (t < y[i])]
        first.append(y[i] - t.min() if len(t) else np.nan)
        if len(t):
            w = wl.get(i, np.array([])); w = w[w >= y[i]]
            if len(w): wlead.append(w.min() - t.min())
    first = np.array(first, float); freq = book.loans.frequency_months.to_numpy()[cand]
    r = pred[pred.status == "scored"]; r = r[(r.t - s) % 28 == 0]; r = r[y[r.i] > r.t]
    lab = y[r.i] <= r.t.to_numpy() + HORIZON
    rec = lambda k: float(np.mean(np.nan_to_num(first, nan=-1) >= k))
    return {"problem_loans": len(cand), "alerts": len(ep), "alerts_per_week": round(len(ep) / ((e - s) / 7), 2),
            "precision": float(right.mean()) if len(ep) else 0., "recall_before_miss": rec(1),
            "recall_30d_before_miss": rec(30), "median_days_before_miss": float(np.nanmedian(first)) if np.isfinite(first).any() else 0.,
            "median_days_before_watchlist": float(np.median(wlead)) if wlead else 0.,
            "average_precision": float(average_precision_score(lab, r.score)),
            "recall_monthly": float(np.mean(np.isfinite(first[freq == 1]))), "recall_quarterly": float(np.mean(np.isfinite(first[freq == 3])))}


def evidence_ok(book, pred):
    """Share of flags whose every quoted number matches a value recomputed from the data."""
    good = n = 0
    for d, g in pred[pred.flagged == 1].groupby("as_of"):
        f = book.facts(o(d))
        for l, ev in zip(g.loan_id, g.evidence):
            n += 1; x = json.loads(ev)
            good += bool(x) and all(q["metric"] in f and abs(f.at[book.row[l], q["metric"]] - q["value"]) <= .1 for q in x)
    return good / n if n else 0.


def coverage(book, pred):
    miss = tot = 0
    for d in sorted(pred.as_of.unique())[::4]:
        want = set(book.ids[book.facts(o(d)).eligible]); tot += len(want); miss += len(want - set(pred.loan_id[pred.as_of == d]))
    weeks = pred.as_of.nunique() / len(range(o(S), o(E) + 1, 7))
    return (1 - miss / max(tot, 1)) * min(weeks, 1)


def run(cmd, **k): subprocess.run(cmd.format(**k), shell=True, check=True)


def one(seed, a, tmp):
    d = f"{tmp}/s{seed}"; full, tr, mid = f"{d}/full", f"{d}/train", f"{d}/mid"
    G.write(G.generate(seed, a.loans), full); truncate(full, tr, CUT); truncate(full, mid, MID)
    run(a.train, data=tr, cutoff=CUT, model=f"{d}/model")
    bt = lambda data, end, out: run(a.backtest, data=data, start=S, end=end, model=f"{d}/model", out=out)
    bt(full, E, f"{d}/p.csv"); bt(mid, MID, f"{d}/m.csv")
    book, p, m = Book(full), pd.read_csv(f"{d}/p.csv"), pd.read_csv(f"{d}/m.csv")
    r = score(book, p)
    j = p[p.as_of <= MID].merge(m, on=["loan_id", "as_of"], how="outer", suffixes=("", "_m"))
    r["future_leak_rows"] = int((~np.isclose(j.score, j.score_m, atol=1e-6) | (j.flagged != j.flagged_m)).sum())
    r["evidence_accuracy"], r["coverage"] = evidence_ok(book, p), coverage(book, p)
    ref = f'"{sys.executable}" "{HERE}/reference.py"'
    run(ref + " train --mode rules --model {m}", m=f"{d}/rules")
    run(ref + " backtest --data {x} --from {s} --to {e} --model {m} --out {out}", x=full, s=S, e=E, m=f"{d}/rules", out=f"{d}/r.csv")
    r["ap_lift_over_rules"] = r["average_precision"] - score(book, pd.read_csv(f"{d}/r.csv"))["average_precision"]
    if a.validate:
        t = G.generate(seed, 600); want = G.make_dirty(t, seed); G.write(t, f"{d}/dirty")
        run(a.validate, data=f"{d}/dirty", out=f"{d}/v.json"); got = json.load(open(f"{d}/v.json"))
        r["defect_counts_wrong"] = sum(got.get("defects", {}).get(k, 0) != v for k, v in want.items())
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("--train", required=True); p.add_argument("--backtest", required=True)
    p.add_argument("--validate"); p.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    p.add_argument("--loans", type=int, default=3000); p.add_argument("--report", default="report.json"); a = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp: res = {s: one(s, a, tmp) for s in a.seeds}
    mean = {k: float(np.mean([r[k] for r in res.values()])) for k in next(iter(res.values()))}
    worst = {k: (min, max) for k in mean}; ok = True; gates = []
    for e in yaml.safe_load(open(f"{HERE}/evals.yaml"))["evals"]:
        if e["kind"] != "runnable": continue
        for g in e["gates"]:
            k = g["metric"]; vals = [r.get(k) for r in res.values()]
            if vals[0] is None: v, passed = None, False
            else:
                v = mean[k] if g.get("across_seeds") == "mean" else (min(vals) if "min" in g else max(vals))
                passed = v >= g["min"] if "min" in g else v <= g["max"]
            ok &= passed; gates.append({"eval": e["id"], "metric": k, "value": v, "target": g.get("min", g.get("max")), "passed": bool(passed)})
            print(f"{'PASS' if passed else 'FAIL'}  {e['id']:<12} {k:<30} {'not run' if v is None else round(v, 3)}  (target {'>=' if 'min' in g else '<='} {g.get('min', g.get('max'))})")
    json.dump({"passed": bool(ok), "gates": gates, "mean": mean, "by_seed": res}, open(a.report, "w"), indent=1)
    sys.exit(0 if ok else 1)
