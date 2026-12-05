"""Command-line entry point for rb-verify."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, NoReturn
from urllib.request import urlopen

from .freshness import FreshnessUsageError, check_usage
from .models import JsonObject, VerificationReport
from .verifier import VERSION, load_and_verify


class _UsageError(ValueError):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        parser.print_usage(sys.stderr)
        print(f"rb-verify: {exc}", file=sys.stderr)
        return 3
    try:
        check_usage(args.current_head, args.fresh_from_witness, args.max_lag)
    except FreshnessUsageError as exc:
        parser.print_usage(sys.stderr)
        print(f"rb-verify: {exc}", file=sys.stderr)
        return 3
    try:
        bank_statement = _read_external_json(args.bank_statement)
        witness = _read_witness_url(args.witness)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"rb-verify: cannot read external input: {exc}", file=sys.stderr)
        return 2
    report = load_and_verify(
        args.bundle,
        args.pubkey,
        witness=witness,
        bank_statement=bank_statement,
        run_twin=args.twin,
        strict_warnings=args.strict_warnings,
        witness_pubkey=args.witness_pubkey,
        current_head=args.current_head,
        fresh_from_witness=args.fresh_from_witness,
        max_lag=args.max_lag or 0,
    )
    _print_report(report)
    if args.json_report is not None:
        args.json_report.write_text(
            json.dumps(report.as_json(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    if report.verdict == "unreadable":
        return 2
    return 1 if report.verdict == "fail" else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rb-verify")
    parser.add_argument("bundle", help="export bundle ZIP")
    parser.add_argument("--pubkey", required=True, help="base64 raw Ed25519 key or key file")
    parser.add_argument("--witness", help="witness checkpoint URL")
    parser.add_argument(
        "--witness-pubkey", help="pinned base64 raw Ed25519 witness key or key file"
    )
    parser.add_argument(
        "--current-head", help="reference ledger head SEQ:HASH for the freshness check"
    )
    parser.add_argument(
        "--fresh-from-witness",
        action="store_true",
        help="use the newest signed witness checkpoint as the freshness reference",
    )
    parser.add_argument(
        "--max-lag", type=int, help="events the reference may be ahead of the receipt (default 0)"
    )
    parser.add_argument("--bank-statement", type=Path, help="external bank statement JSON")
    parser.add_argument("--twin", action="store_true", help="run the optional twin check")
    parser.add_argument("--json", dest="json_report", type=Path, help="write the JSON report")
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="return failure when the report contains warnings",
    )
    return parser


def _read_external_json(path: Path | None) -> JsonObject | None:
    if path is None:
        return None
    value: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError("external bank statement must be a JSON object")
    return value


def _read_witness_url(url: str | None) -> list[JsonObject] | None:
    if url is None:
        return None
    with urlopen(url, timeout=10) as response:
        raw = response.read().decode("utf-8")
    result: list[JsonObject] = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        value: Any = json.loads(line)
        if not isinstance(value, dict):
            raise TypeError("witness response must contain JSON objects")
        result.append(value)
    return result


def _print_report(report: VerificationReport) -> None:
    print(f"rb-verify {VERSION}: {report.verdict} ({report.bundle_id})")
    print("ID  CHECK       RESULT   DETAIL")
    for check in report.checks:
        code = f" [{check.code}]" if check.code is not None else ""
        print(f"{check.id:<3} {check.name:<11} {check.result:<8} {check.detail}{code}")
    for warning in report.warnings:
        print(f"warning: {warning}")


if __name__ == "__main__":
    sys.exit(main())
