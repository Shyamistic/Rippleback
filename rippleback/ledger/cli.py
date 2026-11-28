"""Command-line verification for a live ledger or exported event log."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, cast

from .postgres import PostgresLedger
from .verification import verify_events


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger")
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify", help="verify an event hash chain")
    verify.add_argument("--dsn", default=os.environ.get("RB_PG_DSN"))
    verify.add_argument("--events", type=Path, help="read events.jsonl instead of Postgres")
    verify.add_argument("--from-seq", type=int, default=1)
    verify.add_argument("--to-seq", type=int)
    verify.add_argument("--json", dest="json_path", type=Path, help="write the report to a file")
    return parser


def _load_jsonl(path: Path) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        value: Any = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"line {line_number} is not a JSON object")
        events.append(cast(dict[str, object], value))
    return events


def main(argv: list[str] | None = None) -> int:
    """Run ``ledger verify`` and return a shell exit status."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command != "verify":
        parser.error("a command is required")
    if args.events is not None:
        report = verify_events(_load_jsonl(args.events), args.from_seq, args.to_seq)
    elif args.dsn:
        ledger = PostgresLedger(args.dsn)
        try:
            report = ledger.verify_chain(args.from_seq, args.to_seq)
        finally:
            ledger.close()
    else:
        parser.error("provide --events, --dsn, or RB_PG_DSN")

    output = report.as_dict()
    if args.json_path is not None:
        args.json_path.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    state = "PASS" if report.valid else "FAIL"
    print(f"{state}: {report.events_checked} events, range {report.from_seq}..{report.to_seq}")
    if report.head_hash:
        print(f"head: {report.head_hash}")
    for error in report.errors:
        suffix = "" if error.seq is None else f" (seq {error.seq})"
        print(f"{error.code}{suffix}: {error.message}")
    return 0 if report.valid else 1
