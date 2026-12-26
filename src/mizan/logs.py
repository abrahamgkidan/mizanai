"""Logs without loan data or credentials (SEC-06).

The message of an unexpected error can hold the value that caused it, so only its type and place in the code are logged.
"""

from __future__ import annotations

import logging
import traceback
from pathlib import Path
from typing import Any

OURS = ("mizan", "uvicorn")  # their messages are known to hold no data


def describe(error: BaseException | None) -> str:
    """Each error in the chain, by type, with the places it passed through."""
    lines, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        places = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__)]
        given = error.args[0] if error.args and isinstance(error.args[0], dict) else {}
        code = f" {given['C']}" if len(str(given.get("C", ""))) == 5 else ""  # PostgreSQL's error code
        lines.append(f"{type(error).__name__}{code} at {' > '.join(places) or 'an unknown place'}")
        error = error.__cause__ or error.__context__
    return "\n  after ".join(lines)


class SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        known = record.name.split(".")[0] in OURS
        text = record.getMessage().strip() if known else f"message withheld, from {record.module}:{record.lineno}"
        line = f"{self.formatTime(record)} {record.name} {record.levelname} {text}"
        error = record.exc_info[1] if isinstance(record.exc_info, tuple) else None
        return f"{line}: {describe(error)}" if error else line


def setup() -> None:
    handler: Any = logging.StreamHandler()
    handler.setFormatter(SafeFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.captureWarnings(True)
