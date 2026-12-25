"""Reference systems for the MizanAI command contract. NOT product code; do not import from the product.

  --mode rules : simple rules, the baseline every model must beat
  --mode gbm   : small gradient-boosted model, proof that the thresholds are reachable

  python reference.py train    --mode gbm --data DIR --cutoff YYYY-MM-DD --model DIR
  python reference.py backtest --data DIR --from D1 --to D2 --model DIR --out FILE
  python reference.py validate --data DIR --out FILE
"""
import argparse, json, os, pickle
import numpy as np, pandas as pd
from common import Book, HORIZON, FAR

F = ["avg_days_late_last3", "avg_days_late_prev3", "max_days_late_last6", "split_count_last6", "days_past_due",
     "instalments_due", "lateness_change", "frequency_months", "sector_code"]
o = lambda s: (pd.Timestamp(s) - pd.Timestamp("1970-01-01")).days


def feats(b, t):
    f = b.facts(t); f["frequency_months"] = b.loans.frequency_months
    f["sector_code"] = b.loans.sector.map({s: i for i, s in enumerate(sorted(b.loans.sector.unique()))}); return f


def rules(f):
    return ((f.avg_days_late_last3 / 30).clip(0, 1) * .5 + (f.lateness_change / 20).clip(0, 1) * .25
            + (f.split_count_last6 / 6).clip(0, 1) * .25).to_numpy()


def train(a):
    os.makedirs(a.model, exist_ok=True); m = {"mode": a.mode, "threshold": .42}
    if a.mode == "gbm":
        from sklearn.ensemble import HistGradientBoostingClassifier as H
        b, c = Book(a.data), o(a.cutoff); y0 = b.problems(c); X, y, T = [], [], []
        for t in range(c - HORIZON - 90 - 4 * 365, c - HORIZON - 90 + 1, 28):
            f = feats(b, t); k = (f.eligible & (f.instalments_due >= 3) & (y0 > t)).to_numpy()
            X.append(f.loc[k, F]); y.append(y0[k] <= t + HORIZON); T.append(np.full(k.sum(), t))
        X, y, T = pd.concat(X), np.concatenate(y), np.concatenate(T)
        kw = dict(max_iter=150, learning_rate=.05, max_leaf_nodes=12, min_samples_leaf=60, l2_regularization=5, random_state=0)
        cut = c - HORIZON - 90 - 300; fit = T < cut - HORIZON
        s = H(**kw).fit(X[fit], y[fit]).predict_proba(X[T >= cut])[:, 1]; yy = y[T >= cut]
        q = np.argsort(-s); prec = np.cumsum(yy[q]) / np.arange(1, len(q) + 1)
        good = np.where(prec >= a.precision)[0]
        m["threshold"] = float(s[q][good[-1]]) if len(good) else .6
        m["clf"] = H(**kw).fit(X, y)
    pickle.dump(m, open(f"{a.model}/model.pkl", "wb"))


def backtest(a):
    b = Book(a.data); m = pickle.load(open(f"{a.model}/model.pkl", "rb")); out = []
    for t in range(o(a.start), o(a.to) + 1, 7):
        f = feats(b, t); e = f.eligible.to_numpy(); g = f[e]
        s = rules(g) if m["mode"] == "rules" else m["clf"].predict_proba(g[F])[:, 1]
        ok = (g.instalments_due >= 3).to_numpy(); hit = ok & (s >= m["threshold"])
        ev = [json.dumps([{"metric": k, "value": round(float(r[k]), 2)} for k in ("avg_days_late_last3", "split_count_last6")])
              if h else "[]" for h, (_, r) in zip(hit, g[["avg_days_late_last3", "split_count_last6"]].iterrows())] \
            if hit.any() else ["[]"] * len(g)
        out.append(pd.DataFrame({"loan_id": b.ids[e], "as_of": str(pd.Timestamp("1970-01-01") + pd.Timedelta(days=t))[:10],
                                 "status": np.where(ok, "scored", "insufficient_history"), "score": np.where(ok, s, 0).round(6),
                                 "flagged": hit.astype(int), "evidence": ev}))
    pd.concat(out).to_csv(a.out, index=False)


def validate(a):
    p, l = pd.read_csv(f"{a.data}/payments.csv"), pd.read_csv(f"{a.data}/loans.csv")
    json.dump({"defects": {
        "MISSING_PAID_AT": int(p.paid_at.isna().sum()), "NEGATIVE_AMOUNT": int((p.amount < 0).sum()),
        "ORPHAN_LOAN": int((~p.loan_id.isin(l.loan_id)).sum()), "DUPLICATE_PAYMENT": int(p.duplicated().sum()),
        "RECORDED_BEFORE_PAID": int((p.recorded_at < p.paid_at.fillna("0")).sum())}}, open(a.out, "w"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("cmd", choices=["train", "backtest", "validate"])
    p.add_argument("--mode", default="rules"); p.add_argument("--data"); p.add_argument("--cutoff"); p.add_argument("--model")
    p.add_argument("--from", dest="start"); p.add_argument("--to"); p.add_argument("--out")
    p.add_argument("--precision", type=float, default=.7)
    a = p.parse_args(); globals()[a.cmd](a)
