"""The thin ``rb-check`` command from the bundle contract."""

from __future__ import annotations

import argparse
import json
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.manifest import ManifestError, load_manifest
from harness.scorer import ScoringError, score


class BundleReadError(RuntimeError):
    """A bundle is missing or cannot be decoded."""


@dataclass(frozen=True)
class CheckResult:
    """One human-readable SEED check result."""

    id: str
    name: str
    result: str
    detail: str
    code: str | None = None

    def as_dict(self) -> dict[str, str]:
        result = {
            "id": self.id,
            "name": self.name,
            "result": self.result,
            "detail": self.detail,
        }
        if self.code is not None:
            result["code"] = self.code
        return result


@dataclass(frozen=True)
class CheckReport:
    """The rb-check report, including the ledger stopwatch and optional metrics."""

    verdict: str
    checks: tuple[CheckResult, ...]
    stopwatch: dict[str, Any]
    metrics: dict[str, Any] | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "schema_version": 1,
            "verdict": self.verdict,
            "checks": [check.as_dict() for check in self.checks],
            "stopwatch": self.stopwatch,
        }
        if self.metrics is not None:
            result["metrics"] = self.metrics
        if self.error is not None:
            result["error"] = self.error
        return result


class _Bundle:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._zip: zipfile.ZipFile | None = None
        if path.is_dir():
            self._root = path
        elif path.is_file():
            self._root = None
            try:
                self._zip = zipfile.ZipFile(path)
            except (OSError, zipfile.BadZipFile) as exc:
                raise BundleReadError(f"cannot open bundle {path}: {exc}") from exc
        else:
            raise BundleReadError(f"bundle does not exist: {path}")

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()

    def __enter__(self) -> _Bundle:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def exists(self, name: str) -> bool:
        if self._root is not None:
            return (self._root / name).is_file()
        assert self._zip is not None
        return name in self._zip.namelist()

    def bytes(self, name: str) -> bytes:
        try:
            if self._root is not None:
                return (self._root / name).read_bytes()
            assert self._zip is not None
            return self._zip.read(name)
        except (KeyError, OSError, UnicodeError, ValueError) as exc:
            raise BundleReadError(f"bundle is missing or unreadable: {name}") from exc

    def json(self, name: str) -> object:
        try:
            return json.loads(self.bytes(name).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleReadError(f"bundle member is not JSON: {name}") from exc

    def jsonl(self, name: str) -> list[dict[str, Any]]:
        raw = self.bytes(name).decode("utf-8")
        if raw.lstrip().startswith("["):
            value = self.json(name)
            if not isinstance(value, list):
                raise BundleReadError(f"bundle member is not a JSON object list: {name}")
            return [item for item in value if isinstance(item, dict)]
        records: list[dict[str, Any]] = []
        for line_number, line in enumerate(raw.splitlines(), 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise BundleReadError(f"invalid JSON at {name}:{line_number}") from exc
            if not isinstance(item, dict):
                raise BundleReadError(f"non-object JSON at {name}:{line_number}")
            records.append(item)
        return records


def _receipt(bundle: _Bundle) -> dict[str, Any]:
    value = bundle.json("receipt.json")
    if not isinstance(value, dict):
        raise BundleReadError("receipt.json must contain an object")
    return value


def _member_refs(receipt: Mapping[str, Any]) -> list[str]:
    damage = receipt.get("damage_set")
    if not isinstance(damage, Mapping):
        return []
    members = damage.get("members", [])
    if not isinstance(members, Sequence):
        return []
    return [
        str(member["ref"])
        for member in members
        if isinstance(member, Mapping) and isinstance(member.get("ref"), str)
    ]


def _claim_refs(receipt: Mapping[str, Any]) -> tuple[dict[str, int], set[str]]:
    claims: dict[str, int] = {}
    invalid_open_items: set[str] = set()

    def claim(ref: object) -> None:
        if isinstance(ref, str):
            claims[ref] = claims.get(ref, 0) + 1

    restored = receipt.get("restored_versions", [])
    if isinstance(restored, Sequence):
        for item in restored:
            if isinstance(item, Mapping):
                claim(item.get("tainted_version"))
    effects = receipt.get("effects", [])
    if isinstance(effects, Sequence):
        for item in effects:
            if isinstance(item, Mapping):
                claim(item.get("ref"))
    tasks = receipt.get("tasks", [])
    if isinstance(tasks, Sequence):
        for item in tasks:
            if isinstance(item, Mapping):
                claim(item.get("ref"))
    open_items = receipt.get("open_items", [])
    if isinstance(open_items, Sequence):
        for item in open_items:
            if not isinstance(item, Mapping):
                continue
            ref = item.get("ref")
            claim(ref)
            if item.get("approval") in {"pending", "refused"} and isinstance(ref, str):
                invalid_open_items.add(ref)
    return claims, invalid_open_items


def _count_failures(receipt: Mapping[str, Any]) -> list[str]:
    counts = receipt.get("counts")
    damage = receipt.get("damage_set")
    restored = receipt.get("restored_versions", [])
    effects = receipt.get("effects", [])
    tasks = receipt.get("tasks", [])
    open_items = receipt.get("open_items", [])
    clean = receipt.get("clean_set_merkle")
    if not isinstance(counts, Mapping) or not isinstance(damage, Mapping):
        return ["receipt is missing counts or damage_set"]
    expected = {
        "damage_set": len(damage.get("members", [])),
        "restored": sum(
            1
            for item in restored
            if isinstance(item, Mapping) and item.get("mode") in {"restore", "tombstone"}
        ),
        "rederived": sum(
            1 for item in restored if isinstance(item, Mapping) and item.get("mode") == "rederive"
        ),
        "effects_cancelled": sum(
            1 for item in effects if isinstance(item, Mapping) and item.get("action") == "cancelled"
        ),
        "effects_compensated": sum(
            1
            for item in effects
            if isinstance(item, Mapping) and item.get("action") == "compensated"
        ),
        "tasks_redone": sum(
            1 for item in tasks if isinstance(item, Mapping) and item.get("disposition") == "redone"
        ),
        "tasks_cancelled": sum(
            1
            for item in tasks
            if isinstance(item, Mapping) and item.get("disposition") == "cancelled"
        ),
        "open_items": len(open_items) if isinstance(open_items, Sequence) else 0,
        "clean_versions_untouched": (
            int(clean.get("leaf_count", -1)) if isinstance(clean, Mapping) else -1
        ),
    }
    return [
        f"counts.{key}={counts.get(key)!r}, expected {value}"
        for key, value in expected.items()
        if counts.get(key) != value
    ]


def _leaf_triples(bundle: _Bundle, name: str) -> set[tuple[str, str, str]] | None:
    if not bundle.exists(name):
        return None
    values = bundle.jsonl(name)
    leaves: set[tuple[str, str, str]] = set()
    for value in values:
        fields = (value.get("record_key"), value.get("version_id"), value.get("value_hash"))
        if all(isinstance(field, str) for field in fields):
            leaves.add((fields[0], fields[1], fields[2]))  # type: ignore[arg-type]
    return leaves


def _check_a(receipt: Mapping[str, Any], bundle: _Bundle) -> CheckResult:
    members = _member_refs(receipt)
    claims, invalid_open_items = _claim_refs(receipt)
    missing = sorted(set(members) - set(claims))
    extra = sorted(set(claims) - set(members))
    duplicate = sorted(ref for ref, count in claims.items() if count > 1 and ref in members)
    invalid = sorted(ref for ref in invalid_open_items if ref in members)
    count_errors = _count_failures(receipt)
    clean = receipt.get("clean_set_merkle")
    roots_equal = isinstance(clean, Mapping) and clean.get("root_before") == clean.get("root_after")
    before = _leaf_triples(bundle, "state/clean_before.jsonl")
    after = _leaf_triples(bundle, "state/clean_after.jsonl")
    leaf_error = before is not None and after is not None and before != after
    if missing or extra or duplicate or invalid or count_errors or not roots_equal or leaf_error:
        details: list[str] = []
        if missing:
            details.append(f"unaccounted={missing}")
        if extra:
            details.append(f"overclaimed={extra}")
        if duplicate:
            details.append(f"double_claimed={duplicate}")
        if invalid:
            details.append(f"unapproved_open_items={invalid}")
        if count_errors:
            details.extend(count_errors)
        if not roots_equal:
            details.append("clean Merkle roots differ")
        if leaf_error:
            details.append("clean leaf files differ")
        return CheckResult(
            "A",
            "every change put right",
            "fail",
            "; ".join(details),
            "E_CHANGE_NOT_PUT_RIGHT",
        )
    return CheckResult(
        "A",
        "every change put right",
        "pass",
        f"{len(members)} damage-set members accounted for; clean roots match",
    )


def _check_b(receipt: Mapping[str, Any], bundle: _Bundle) -> CheckResult:
    clean = receipt.get("clean_set_merkle")
    roots_equal = isinstance(clean, Mapping) and clean.get("root_before") == clean.get("root_after")
    before = _leaf_triples(bundle, "state/clean_before.jsonl")
    after = _leaf_triples(bundle, "state/clean_after.jsonl")
    if before is not None and after is not None and before != after:
        return CheckResult(
            "B",
            "every healthy agent's work survived",
            "fail",
            "clean_before.jsonl and clean_after.jsonl differ",
            "E_CLEAN_SET_CHANGED",
        )
    if not roots_equal:
        return CheckResult(
            "B",
            "every healthy agent's work survived",
            "fail",
            "clean Merkle roots differ",
            "E_CLEAN_SET_CHANGED",
        )
    detail = "clean-before and clean-after sets are identical"
    if before is None or after is None:
        detail += " by receipt roots (leaf files not bundled)"
    return CheckResult("B", "every healthy agent's work survived", "pass", detail)


def _event_time(event: Mapping[str, Any]) -> datetime | None:
    value = event.get("ts")
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _duration(start: Mapping[str, Any] | None, end: Mapping[str, Any] | None) -> float | None:
    if start is None or end is None:
        return None
    first = _event_time(start)
    last = _event_time(end)
    if first is None or last is None:
        return None
    return max(0.0, (last - first).total_seconds())


def _stopwatch(receipt: Mapping[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    source = receipt.get("stopwatch")
    if not isinstance(source, Mapping):
        return {}
    ordered = sorted(events, key=lambda event: int(event.get("seq", 0)))
    by_seq = {int(event["seq"]): event for event in ordered if isinstance(event.get("seq"), int)}
    onset_point = source.get("onset")
    identified_point = source.get("identified")
    fenced_point = source.get("fenced")
    repaired_point = source.get("repaired")
    verified_point = source.get("verified")
    roots = {
        str(root.get("ref"))
        for root in receipt.get("roots", [])
        if isinstance(root, Mapping) and isinstance(root.get("ref"), str)
    }
    alert: Mapping[str, Any] | None = None
    fence: Mapping[str, Any] | None = None
    for event in ordered:
        payload = event.get("payload")
        if not isinstance(payload, Mapping):
            continue
        if event.get("kind") == "alert" and alert is None:
            candidates = payload.get("root_candidates", [])
            refs = {
                str(candidate.get("ref"))
                for candidate in candidates
                if isinstance(candidate, Mapping) and isinstance(candidate.get("ref"), str)
            }
            if refs & roots:
                alert = event
        if event.get("kind") == "fence" and payload.get("operation") == "install" and fence is None:
            fence = event
    onset_event = (
        by_seq.get(int(onset_point.get("seq", 0))) if isinstance(onset_point, Mapping) else None
    )
    identified_event = (
        alert or by_seq.get(int(identified_point.get("seq", 0)))
        if isinstance(identified_point, Mapping)
        else alert
    )
    fence_event = (
        fence or by_seq.get(int(fenced_point.get("seq", 0)))
        if isinstance(fenced_point, Mapping)
        else fence
    )
    return {
        "onset": onset_point,
        "identified": identified_point,
        "fenced": fenced_point,
        "repaired": repaired_point,
        "verified": verified_point,
        "identify_seconds": (
            _duration(onset_event, identified_event)
            if onset_event is not None and identified_event is not None
            else source.get("identify_seconds")
        ),
        "contain_seconds": (
            _duration(onset_event, fence_event)
            if onset_event is not None and fence_event is not None
            else source.get("contain_seconds")
        ),
        "repair_seconds": source.get("repair_seconds"),
    }


def _bundle_run(
    bundle: _Bundle, receipt: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, Any]:
    run: dict[str, Any] = {
        "run_id": receipt.get("run_id", "unknown"),
        "seed": 0,
        "events": events,
        "receipt": receipt,
    }
    before = _leaf_triples(bundle, "state/clean_before.jsonl")
    after = _leaf_triples(bundle, "state/clean_after.jsonl")
    if before is not None:
        run["clean_before"] = [
            {"record_key": key, "version_id": version, "value_hash": digest}
            for key, version, digest in before
        ]
    if after is not None:
        run["clean_after"] = [
            {"record_key": key, "version_id": version, "value_hash": digest}
            for key, version, digest in after
        ]
    return run


def check_bundle(bundle_path: str | Path, manifest_path: str | Path | None = None) -> CheckReport:
    """Run the two SEED checks and return the ledger stopwatch."""
    path = Path(bundle_path)
    with _Bundle(path) as bundle:
        receipt = _receipt(bundle)
        events = bundle.jsonl("events.jsonl") if bundle.exists("events.jsonl") else []
        check_a = _check_a(receipt, bundle)
        check_b = _check_b(receipt, bundle)
        stopwatch = _stopwatch(receipt, events)
        metrics: dict[str, Any] | None = None
        if manifest_path is not None:
            try:
                manifest = load_manifest(manifest_path, reveal_ground_truth=True)
                metrics = score(_bundle_run(bundle, receipt, events), manifest).as_dict()
            except (ManifestError, ScoringError, OSError) as exc:
                raise BundleReadError(f"cannot score bundle against manifest: {exc}") from exc
        verdict = "pass" if check_a.result == "pass" and check_b.result == "pass" else "fail"
        return CheckReport(verdict, (check_a, check_b), stopwatch, metrics)


def _text(report: CheckReport) -> str:
    lines = [
        f"Check A, {report.checks[0].name}: {report.checks[0].result.upper()}",
        f"Check B, {report.checks[1].name}: {report.checks[1].result.upper()}",
    ]
    stopwatch = report.stopwatch
    lines.append(
        "Stopwatch: "
        f"identify={_seconds(stopwatch.get('identify_seconds'))}; "
        f"contain={_seconds(stopwatch.get('contain_seconds'))}; "
        f"repair={_seconds(stopwatch.get('repair_seconds'))}"
    )
    if report.metrics is not None:
        lines.append(
            "Metrics: "
            f"repair_recall={report.metrics['repair_recall']}; "
            f"healthy_retention={report.metrics['healthy_retention']}"
        )
    if report.error is not None:
        lines.append(f"Error: {report.error}")
    return "\n".join(lines)


def _seconds(value: object) -> str:
    if isinstance(value, (int, float)):
        return f"{float(value):.3f}s"
    return "unknown"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rb-check", description="Run SEED's two bundle checks.")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--json", dest="json_path", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``rb-check``."""
    args = _parser().parse_args(argv)
    try:
        report = check_bundle(args.bundle, args.manifest)
    except BundleReadError as exc:
        report = CheckReport("unreadable", (), {}, error=str(exc))
        print(_text(report))
        if args.json_path is not None:
            args.json_path.write_text(
                json.dumps(report.as_dict(), indent=2) + "\n", encoding="utf-8"
            )
        return 2
    print(_text(report))
    if args.json_path is not None:
        args.json_path.write_text(
            json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return 0 if report.verdict == "pass" else 1


__all__ = ["BundleReadError", "CheckReport", "CheckResult", "check_bundle", "main"]
