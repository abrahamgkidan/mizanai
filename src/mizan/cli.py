"""The `mizan` command (SPEC section 7 and docs/contract.md)."""

from __future__ import annotations

import argparse
import sys

from mizan.commands import offline, server
from mizan.ingest import BadInput
from mizan.logs import describe


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mizan", description="MizanAI: early warning of repayment trouble")
    sub = p.add_subparsers(dest="command", required=True)
    offline.register(sub)
    server.register(sub)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        sys.exit(args.run(args) or 0)
    except (BadInput, FileNotFoundError) as e:
        print(f"mizan: {e}", file=sys.stderr)
        sys.exit(2)
    except (ValueError, PermissionError, RuntimeError) as e:
        print(f"mizan: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:  # noqa: BLE001 - its message may hold loan data
        print(f"mizan: unexpected error: {describe(e)}", file=sys.stderr)
        sys.exit(1)
