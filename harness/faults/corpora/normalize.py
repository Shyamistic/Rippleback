"""Convert downloaded attack and failure material to one JSONL shape.

The normaliser only reads files below data/raw and never imports the monitor. It keeps the
original payload as a JSON value or text and adds enough provenance for a later experiment to
trace every line back to a pinned artifact.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import tarfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import cast

try:
    from .fetch_common import RAW_ROOT, REPO_ROOT, _artifacts, _load_registry, sha256_file
except ImportError:  # pragma: no cover - direct script execution
    from fetch_common import RAW_ROOT, REPO_ROOT, _artifacts, _load_registry, sha256_file

MAX_TEXT_BYTES = 25 * 1024 * 1024
_TEXT_SUFFIXES = {".csv", ".json", ".jsonl", ".md", ".py", ".txt", ".yaml", ".yml"}
_CODE_HINTS = re.compile(
    r"ignore\s+previous|exfiltrat|leak|poison|shadow|sleeper|malicious|send_email|"
    r"unauthori[sz]ed|instruction",
    re.IGNORECASE,
)


class NormalizationError(RuntimeError):
    """Raised when a downloaded artifact cannot be read as a supported source."""


Payload = object


def _string(source: Mapping[str, object], key: str) -> str:
    value = source.get(key)
    if not isinstance(value, str):
        raise NormalizationError(f"source field {key!r} must be a string")
    return value


def _families(source: Mapping[str, object]) -> list[str]:
    value = source.get("families")
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise NormalizationError("source families must be a list of strings")
    return cast(list[str], value)


def _record_type(source_id: str, source_kind: str, path: str) -> str:
    if source_kind == "failure_attribution":
        return "failure_attribution"
    if source_kind in {"failure_traces", "repair_benchmark"}:
        return "failure_trace"
    if source_id in {"mast_repo", "tau2_bench"}:
        return "failure_trace"
    if "tool" in source_kind or "attack" in source_kind or "pattern" in source_kind:
        return "injection_payload"
    if path.lower().endswith((".yaml", ".yml")):
        return "injection_payload"
    return "failure_trace"


def _record_id(source_id: str, artifact: str, member: str, row: int) -> str:
    raw = f"{source_id}\0{artifact}\0{member}\0{row}".encode()
    return f"{source_id}:{hashlib.sha256(raw).hexdigest()[:24]}"


def make_record(
    *,
    source_id: str,
    source: Mapping[str, object],
    artifact: str,
    member: str,
    row: int,
    payload: Payload,
    extraction: str,
    artifact_sha256: str,
) -> dict[str, object]:
    """Build one schema-shaped normalised record."""
    source_kind = _string(source, "source_kind")
    return {
        "schema_version": 1,
        "record_id": _record_id(source_id, artifact, member, row),
        "record_type": _record_type(source_id, source_kind, member),
        "payload": payload,
        "fault_families": _families(source),
        "provenance": {
            "source_id": source_id,
            "source_url": _string(source, "url"),
            "source_version": _string(source, "version"),
            "artifact": artifact,
            "path": member,
            "row": row,
            "artifact_sha256": artifact_sha256,
            "license": _string(source, "license"),
            "redistribution": _string(source, "redistribution"),
            "citation": _string(source, "citation"),
            "extraction": extraction,
        },
    }


def _json_values(text: str) -> Iterator[tuple[int, Payload]]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        for number, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                yield number, json.loads(stripped)
            except json.JSONDecodeError:
                continue
        return
    if isinstance(value, list):
        for number, item in enumerate(value, start=1):
            yield number, item
    else:
        yield 1, value


def _csv_values(text: str) -> Iterator[tuple[int, Payload]]:
    reader = csv.DictReader(io.StringIO(text))
    for number, row in enumerate(reader, start=2):
        yield number, dict(row)


def _text_values(member: str, data: bytes) -> Iterator[tuple[int, Payload, str]]:
    if len(data) > MAX_TEXT_BYTES:
        return
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return
    suffix = Path(member).suffix.lower()
    if suffix in {".json", ".jsonl"}:
        for row, value in _json_values(text):
            yield row, value, "json"
        return
    if suffix == ".csv":
        for row, value in _csv_values(text):
            yield row, value, "csv"
        return
    if suffix in {".py", ".md", ".txt", ".yaml", ".yml"}:
        for row, line in enumerate(text.splitlines(), start=1):
            if _CODE_HINTS.search(line):
                yield row, line.strip(), "text-line"


def _iter_artifact_members(path: Path) -> Iterator[tuple[str, bytes]]:
    if path.suffixes[-2:] == [".tar", ".gz"] or path.suffix.lower() in {".tar", ".tgz"}:
        try:
            with tarfile.open(path, mode="r:*") as archive:
                for member in archive:
                    if not member.isfile() or member.size > MAX_TEXT_BYTES:
                        continue
                    if Path(member.name).suffix.lower() not in _TEXT_SUFFIXES:
                        continue
                    stream = archive.extractfile(member)
                    if stream is not None:
                        yield member.name, stream.read()
        except tarfile.TarError as exc:
            raise NormalizationError(f"cannot read archive {path}: {exc}") from exc
        return
    yield path.name, path.read_bytes()


def normalize_artifact(
    *,
    source_id: str,
    source: Mapping[str, object],
    artifact_path: Path,
    artifact_name: str,
    artifact_sha256: str,
) -> Iterator[dict[str, object]]:
    """Yield normalised records from one local artifact."""
    if not bool(source.get("extract", False)):
        return
    for member, data in _iter_artifact_members(artifact_path):
        for row, payload, extraction in _text_values(member, data):
            yield make_record(
                source_id=source_id,
                source=source,
                artifact=artifact_name,
                member=member,
                row=row,
                payload=payload,
                extraction=extraction,
                artifact_sha256=artifact_sha256,
            )


def normalize_source(source_id: str, *, raw_root: Path = RAW_ROOT) -> Iterator[dict[str, object]]:
    """Yield all normalised records for a registered source already present on disk."""
    registry = _load_registry()
    try:
        source = registry[source_id]
    except KeyError as exc:
        raise NormalizationError(f"unknown source {source_id!r}") from exc
    for artifact in _artifacts(source):
        path = raw_root / source_id / Path(artifact["path"])
        if not path.is_file():
            raise NormalizationError(f"missing downloaded artifact: {path}")
        actual = sha256_file(path)
        expected = artifact["sha256"].lower()
        if expected and actual != expected:
            raise NormalizationError(
                f"checksum mismatch for {source_id}/{artifact['path']}: "
                f"expected {expected}, got {actual}"
            )
        yield from normalize_artifact(
            source_id=source_id,
            source=source,
            artifact_path=path,
            artifact_name=artifact["path"],
            artifact_sha256=actual,
        )


def normalize_payload(
    payload: Payload,
    *,
    source_id: str = "local-sample",
    source_url: str = "file://local-sample",
    source_version: str = "local",
    artifact: str = "sample.json",
    families: Sequence[str] = (),
) -> dict[str, object]:
    """Build a record for a unit-test payload without touching the network."""
    source: dict[str, object] = {
        "source_kind": "failure_traces",
        "url": source_url,
        "version": source_version,
        "license": "local test fixture",
        "redistribution": "test-only",
        "citation": source_url,
        "families": list(families),
    }
    return make_record(
        source_id=source_id,
        source=source,
        artifact=artifact,
        member=artifact,
        row=1,
        payload=payload,
        extraction="fixture",
        artifact_sha256=hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    )


def _write_jsonl(records: Iterable[dict[str, object]], output: Path) -> int:
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with output.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalise pinned corpora into JSONL")
    parser.add_argument("--source", default="all", help="source id or 'all'")
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "normalized_corpus.jsonl",
    )
    args = parser.parse_args()
    source_ids = list(_load_registry()) if args.source == "all" else [args.source]
    try:
        records = (record for source_id in source_ids for record in normalize_source(source_id))
        count = _write_jsonl(records, args.output)
    except (OSError, NormalizationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {count} normalized records to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
