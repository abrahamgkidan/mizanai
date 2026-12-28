"""Dates are held as whole days since 1970-01-01 so that comparisons are exact and fast."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

NEVER = 10**7  # later than any real date
HERE = ZoneInfo("Africa/Addis_Ababa")
EPOCH = dt.date(1970, 1, 1)


def to_day(value: str | dt.date) -> int:
    d = dt.date.fromisoformat(value[:10]) if isinstance(value, str) else value
    return (d - EPOCH).days


def to_iso(day: int) -> str:
    return (EPOCH + dt.timedelta(days=int(day))).isoformat()


def series_to_days(s: pd.Series) -> np.ndarray:
    """Whole days. Anything but a full YYYY-MM-DD date becomes NEVER; a partial date is never completed by guessing."""
    t = pd.to_datetime(s.where(s.str.fullmatch(r"\d{4}-\d\d-\d\d")), errors="coerce", format="%Y-%m-%d")
    out = np.full(len(t), NEVER, dtype=np.int64)
    ok = t.notna().to_numpy()
    out[ok] = t[ok].to_numpy().astype("datetime64[D]").astype(np.int64)
    return out
