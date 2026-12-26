"""Commands that work on files alone and need no database."""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from typing import Any

import pandas as pd

from mizan import report as reporting
from mizan import runs
from mizan.asof import Portfolio
from mizan.dates import to_day
from mizan.ingest import DEFAULT_MAX_DEFECT_RATE, BadInput, Batch, Mapping, read_batch
from mizan.model import SEED, Settings, load_model, save_model
from mizan.model import train as train_model
from mizan.scoring import score_range


def iso_date(text: str) -> str:
    try:
        to_day(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date; use YYYY-MM-DD") from e
    return text


def add_data(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data", required=True, help="folder with the lender's CSV files")
    p.add_argument("--mapping", help="YAML file mapping the lender's names and codes")
    p.add_argument("--max-defect-rate", type=float, default=DEFAULT_MAX_DEFECT_RATE)


def register(sub: Any) -> None:
    p = sub.add_parser("validate", help="count and list defects")
    add_data(p)
    p.add_argument("--report", required=True)
    p.set_defaults(run=validate)

    p = sub.add_parser("train", help="fit a model on what was recorded by a date")
    add_data(p)
    p.add_argument("--cutoff", required=True, type=iso_date)
    p.add_argument("--model", required=True)
    p.add_argument("--mode", choices=["auto", "rules"], default="auto")
    p.set_defaults(run=train)

    for name in ("backtest", "score"):
        p = sub.add_parser(name)
        add_data(p)
        if name == "backtest":
            p.add_argument("--from", dest="start", required=True, type=iso_date)
            p.add_argument("--to", dest="end", required=True, type=iso_date)
        else:
            p.add_argument("--as-of", dest="start", required=True, type=iso_date)
        p.add_argument("--model", required=True)
        p.add_argument("--out", required=True)
        p.set_defaults(run=score)

    p = sub.add_parser("report", help="measure a back-test against what happened")
    add_data(p)
    p.add_argument("--backtest", required=True)
    p.add_argument("--from", dest="start", required=True, type=iso_date)
    p.add_argument("--to", dest="end", required=True, type=iso_date)
    p.add_argument("--data-end", required=True, type=iso_date)
    p.add_argument("--note", default="", help="a statement to print, such as an assumed recording delay")
    p.add_argument("--out", required=True)
    p.set_defaults(run=report)


def open_batch(a: argparse.Namespace) -> Batch:
    if not Path(a.data).is_dir():
        raise BadInput(f"no such folder: {a.data}")
    return read_batch(a.data, Mapping.load(a.mapping), a.max_defect_rate)


def validate(a: argparse.Namespace) -> None:
    Path(a.report).write_text(json.dumps(open_batch(a).report, indent=1), encoding="utf-8")


def train(a: argparse.Namespace) -> None:
    batch = open_batch(a).require_accepted()
    # Only what the bank's system held at the cut-off may shape the model, whatever the files contain.
    # A loan with rows set aside may look worse or better than it was, so it is not used to learn from.
    sound = dataclasses.replace(batch, tables=without(batch.tables, set(batch.set_aside)))
    known = known_by(sound, to_day(a.cutoff))
    settings = Settings()
    model = train_model(Portfolio(known), a.cutoff, a.mode, settings)
    model.info |= {"data_fingerprint": batch.fingerprint, "loans_left_out": len(batch.set_aside)}
    digest = save_model(model, a.model)
    conf = {**dataclasses.asdict(settings), "mode": a.mode, "cutoff": a.cutoff}
    metrics = {
        **{k: v for k, v in model.info.items() if k != "reference"},
        "kind": model.kind,
        "threshold": model.threshold,
    }
    runs.write(Path(a.model) / "run.json", runs.record("train", batch.fingerprint, conf, metrics, digest, SEED))
    print(f"{model.kind} model, threshold {model.threshold:.3f}: {model.info.get('choice')}")


def without(tables: dict[str, Any], loans: set[str]) -> dict[str, Any]:
    return {k: t[~t.loan_id.isin(loans)] for k, t in tables.items()} if loans else tables


def known_by(batch: Batch, day: int) -> dict[str, Any]:
    t = dict(batch.tables)
    t["loans"] = t["loans"][t["loans"].disbursed_at <= day]
    for name in ("schedule", "payments", "events", "watchlist"):
        t[name] = t[name][t[name].loan_id.isin(t["loans"].loan_id)]
    t["payments"] = t["payments"][t["payments"].recorded_at <= day]
    t["events"] = t["events"][t["events"].event_date <= day]
    t["watchlist"] = t["watchlist"][t["watchlist"].entered_at <= day]
    return t


def score(a: argparse.Namespace) -> None:
    batch = open_batch(a).require_accepted()
    model = load_model(a.model)
    end = getattr(a, "end", a.start)
    out = score_range(Portfolio(batch.tables), model, to_day(a.start), to_day(end))
    out.to_csv(a.out, index=False)
    conf = {"from": a.start, "to": end, "threshold": model.threshold, "kind": model.kind,
            "training_cutoff": model.info.get("cutoff")}  # fmt: skip
    metrics = {"rows": len(out), "flagged": int(out.flagged.sum()),
               "insufficient_history": int((out.status != "scored").sum())}  # fmt: skip
    model_sha = json.loads((Path(a.model) / "model.json").read_text(encoding="utf-8"))["sha256"]
    rec = runs.record(a.command, batch.fingerprint, {**conf, "model_sha256": model_sha}, metrics,
                      runs.sha256_file(a.out), SEED)  # fmt: skip
    runs.write(f"{a.out}.run.json", rec)


def report(a: argparse.Namespace) -> None:
    batch = open_batch(a).require_accepted()
    pred = pd.read_csv(a.backtest, dtype={"loan_id": str})
    side = Path(f"{a.backtest}.run.json")
    rec = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
    conf = rec.get("settings", {})
    if conf and rec["data_fingerprint"] != batch.fingerprint:
        raise BadInput("this back-test was made from different data")
    if conf and (conf["from"], conf["to"]) != (a.start, a.end):
        raise BadInput(f"this back-test covers {conf['from']} to {conf['to']}, not {a.start} to {a.end}")
    r = reporting.build(Portfolio(batch.tables), pred, a.start, a.end, a.data_end, conf.get("threshold"),
                        conf.get("kind", ""), a.note, conf.get("training_cutoff"))  # fmt: skip
    r["data_fingerprint"], r["model_sha256"] = batch.fingerprint, conf.get("model_sha256")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(r, indent=1), encoding="utf-8")
    (out / "report.html").write_text(reporting.to_html(r), encoding="utf-8")
