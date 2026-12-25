"""Read a lender's export, name every defect, and keep only the sound rows (ING-01 to ING-05).

Nothing is repaired. A defective row is set aside with its line number and codes; the rest carry on.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from mizan.dates import NEVER, series_to_days

CONTRACT: dict[str, list[str]] = {
    "loans": ["loan_id", "borrower_id", "sector", "district", "product", "disbursed_at", "principal", "currency",
              "frequency_months", "instalment_count"],
    "schedule": ["loan_id", "instalment_no", "due_date", "amount_due"],
    "payments": ["loan_id", "instalment_no", "paid_at", "recorded_at", "amount"],
    "events": ["loan_id", "event_type", "event_date"],
    "watchlist": ["loan_id", "entered_at"],
}  # fmt: skip
DATES = {"disbursed_at", "due_date", "paid_at", "recorded_at", "event_date", "entered_at"}
NUMBERS = {"principal", "amount_due", "amount"}
INTEGERS = {"frequency_months", "instalment_count", "instalment_no"}
EVENT_TYPES = {"restructured", "written_off"}
KEYS = {"loans": ["loan_id"], "schedule": ["loan_id", "instalment_no"]}

DEFECTS = ("MISSING_PAID_AT", "NEGATIVE_AMOUNT", "ORPHAN_LOAN", "RECORDED_BEFORE_PAID", "DUPLICATE_PAYMENT")
OTHER_DEFECTS = ("INVALID_VALUE", "UNKNOWN_INSTALMENT", "DUPLICATE_KEY")
DEFAULT_MAX_DEFECT_RATE = 0.02


class BadInput(ValueError):
    """The files cannot be read as the data contract."""


class BatchRejected(BadInput):
    """Too many defective rows."""


@dataclass(frozen=True)
class Mapping:
    files: dict[str, str] = field(default_factory=dict)
    columns: dict[str, dict[str, str]] = field(default_factory=dict)
    codes: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path | None) -> Mapping:
        if path is None:
            return cls()
        try:
            raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as e:
            raise BadInput(f"cannot read mapping {path}: {e}") from e
        if not isinstance(raw, dict) or (unknown := set(raw) - {"files", "columns", "codes"}):
            raise BadInput(f"mapping: unknown section {sorted(unknown) if isinstance(raw, dict) else raw!r}")
        for section in raw.values():
            for table in section or {}:
                if table not in CONTRACT:
                    raise BadInput(f"mapping: unknown table {table!r}")
        for section in ("columns", "codes"):
            for table, cols in (raw.get(section) or {}).items():
                if bad := set(cols) - set(CONTRACT[table]):
                    raise BadInput(f"mapping: {table} has no column {sorted(bad)}")
        codes = {
            t: {c: {str(k): str(v) for k, v in m.items()} for c, m in cols.items()}
            for t, cols in (raw.get("codes") or {}).items()
        }
        return cls(raw.get("files") or {}, raw.get("columns") or {}, codes)


@dataclass
class Batch:
    """Sound rows only, plus the account of what was set aside."""

    tables: dict[str, pd.DataFrame]
    report: dict[str, Any]
    fingerprint: str
    set_aside: dict[str, int]  # loan -> how many of its rows were left out

    @property
    def accepted(self) -> bool:
        return bool(self.report["accepted"])

    def require_accepted(self) -> Batch:
        if not self.accepted:
            r = self.report
            raise BatchRejected(
                f"batch rejected: {r['rows_defective']} of {r['rows_total']} rows are defective "
                f"({r['defect_rate']:.2%}, limit {r['max_defect_rate']:.2%})"
            )
        return self


def _read(data: Path, table: str, mapping: Mapping) -> pd.DataFrame:
    path = data / mapping.files.get(table, f"{table}.csv")
    try:
        # blank lines are kept so that reported line numbers match the file
        raw = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig", skip_blank_lines=False)
    except FileNotFoundError as e:
        raise BadInput(f"missing file: {path.name}") from e
    except (UnicodeDecodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as e:
        raise BadInput(f"cannot read {path.name}: {e}") from e
    names = {c: mapping.columns.get(table, {}).get(c, c) for c in CONTRACT[table]}
    if missing := [n for n in names.values() if n not in raw.columns]:
        raise BadInput(f"{path.name}: missing column {', '.join(missing)}")
    out = pd.DataFrame({c: raw[n].fillna("").astype(str).str.strip() for c, n in names.items()})
    for col, codes in mapping.codes.get(table, {}).items():
        out[col] = out[col].map(lambda v, m=codes: m.get(v, v))
    return out


def _typed(table: str, t: pd.DataFrame, bad: np.ndarray) -> pd.DataFrame:
    """Parse columns; mark unreadable values in `bad`. A missing paid_at has its own code, so it is not marked."""
    out = {}
    for c in t.columns:
        blank = (t[c] == "").to_numpy()
        if c in DATES:
            days = series_to_days(t[c])
            unreadable = days == NEVER
            bad |= unreadable & ~blank if c == "paid_at" else unreadable
            out[c] = days
        elif c in NUMBERS or c in INTEGERS:
            v = pd.to_numeric(t[c], errors="coerce").to_numpy(dtype=float)
            wrong = ~np.isfinite(v)
            if c in INTEGERS:
                wrong |= np.nan_to_num(v) != np.round(np.nan_to_num(v))
                wrong |= np.nan_to_num(v) < 1
            bad |= wrong
            v = np.where(wrong, 0, v)
            out[c] = v.astype(np.int64) if c in INTEGERS else v
        else:
            bad |= blank
            out[c] = t[c].to_numpy()
    return pd.DataFrame(out)


def _pairs(t: pd.DataFrame) -> pd.MultiIndex:
    return pd.MultiIndex.from_arrays([t.loan_id, t.instalment_no])


def fingerprint(tables: dict[str, pd.DataFrame]) -> str:
    """Identifies the content after mapping, so a renamed file with the same rows is the same batch."""
    h = hashlib.sha256()
    for name in CONTRACT:
        h.update(name.encode())
        h.update(json.dumps(tables[name].to_numpy().tolist(), ensure_ascii=False).encode())
    return h.hexdigest()


def read_batch(
    data: str | Path, mapping: Mapping | None = None, max_defect_rate: float = DEFAULT_MAX_DEFECT_RATE
) -> Batch:
    mapping = mapping or Mapping()
    raw = {t: _read(Path(data), t, mapping) for t in CONTRACT}
    found: dict[str, dict[str, np.ndarray]] = {t: {} for t in CONTRACT}
    typed: dict[str, pd.DataFrame] = {}
    for name, t in raw.items():
        bad = np.zeros(len(t), dtype=bool)
        typed[name] = _typed(name, t, bad)
        found[name]["INVALID_VALUE"] = bad

    for name, key in KEYS.items():
        readable = ~found[name]["INVALID_VALUE"]
        # on parsed values, so that 1 and 01 are the same instalment
        again = np.zeros(len(readable), dtype=bool)
        again[readable] = typed[name][readable].duplicated(key).to_numpy()
        found[name]["DUPLICATE_KEY"] = again
    for name, col in (("loans", "principal"), ("schedule", "amount_due"), ("payments", "amount")):
        found[name]["NEGATIVE_AMOUNT"] = typed[name][col].to_numpy() < 0
    found["events"]["INVALID_VALUE"] |= ~typed["events"].event_type.isin(EVENT_TYPES).to_numpy()

    def sound(name: str) -> pd.DataFrame:
        return typed[name][~np.logical_or.reduce(list(found[name].values()))]

    known = set(sound("loans").loan_id)
    for name in ("schedule", "payments", "events", "watchlist"):
        found[name]["ORPHAN_LOAN"] = ~typed[name].loan_id.isin(known).to_numpy()

    p = typed["payments"]
    found["payments"]["MISSING_PAID_AT"] = (raw["payments"].paid_at == "").to_numpy()
    found["payments"]["RECORDED_BEFORE_PAID"] = ((p.recorded_at < p.paid_at) & (p.paid_at != NEVER)).to_numpy()
    found["payments"]["DUPLICATE_PAYMENT"] = raw["payments"].duplicated().to_numpy()
    found["payments"]["UNKNOWN_INSTALMENT"] = (
        ~_pairs(p).isin(_pairs(sound("schedule"))) & ~found["payments"]["ORPHAN_LOAN"]
    )

    counts = dict.fromkeys((*DEFECTS, *OTHER_DEFECTS), 0)
    rows: list[dict[str, Any]] = []
    clean: dict[str, pd.DataFrame] = {}
    left_out: Counter[str] = Counter()
    for name, codes in found.items():
        for code, mask in codes.items():
            counts[code] += int(mask.sum())
        any_bad = np.logical_or.reduce(list(codes.values()))
        for i in np.flatnonzero(any_bad):
            rows.append({"table": name, "line": int(i) + 2, "codes": sorted(c for c, m in codes.items() if m[i])})
        clean[name] = typed[name][~any_bad].reset_index(drop=True)
        # a spare copy that was dropped changes nothing about the loan
        harmful = np.logical_or.reduce([m for c, m in codes.items() if c != "DUPLICATE_PAYMENT"])
        left_out.update(typed[name].loan_id[harmful])
    # A loan whose schedule has nothing sound cannot be scored, but it stays visible in the loans table.
    total = sum(len(t) for t in raw.values())
    rate = len(rows) / total if total else 0.0
    report = {
        "defects": {c: counts[c] for c in DEFECTS},
        "other_defects": {c: counts[c] for c in OTHER_DEFECTS},
        "rows_total": total,
        "rows_defective": len(rows),
        "defect_rate": round(rate, 6),
        "max_defect_rate": max_defect_rate,
        "accepted": rate <= max_defect_rate and len(clean["loans"]) > 0,
        "rows": rows,
    }
    known = set(clean["loans"].loan_id)
    return Batch(clean, report, fingerprint(raw), {k: n for k, n in left_out.items() if k in known})
