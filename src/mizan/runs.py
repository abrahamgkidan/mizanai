"""Run records (MLO-01): enough to say what produced a file, and to produce it again."""

from __future__ import annotations

import hashlib
import json
import platform
from functools import cache
from pathlib import Path
from typing import Any

import numpy
import sklearn

import mizan


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@cache
def code_version() -> str:
    """Package version plus a digest of the installed source, so an edited copy is never mistaken for a release."""
    h = hashlib.sha256()
    root = Path(mizan.__file__).parent
    for p in sorted(root.rglob("*.py")):
        h.update(p.relative_to(root).as_posix().encode() + p.read_bytes())
    return f"{mizan.__version__}+{h.hexdigest()[:12]}"


def record(
    kind: str, fingerprint: str, settings: dict[str, Any], metrics: dict[str, Any], output_sha256: str, seed: int
) -> dict[str, Any]:
    return {
        "kind": kind,
        "data_fingerprint": fingerprint,
        "code_version": code_version(),
        "libraries": {"python": platform.python_version(), "numpy": numpy.__version__, "sklearn": sklearn.__version__},
        "settings": settings,
        "seed": seed,
        "metrics": metrics,
        "output_sha256": output_sha256,
    }


def write(path: str | Path, rec: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(rec, indent=1), encoding="utf-8")
