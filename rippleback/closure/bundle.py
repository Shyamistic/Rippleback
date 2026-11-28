"""Read what the closure needs from an exported bundle (contracts/bundle.md sections 1 and 3).

Two things: the event bodies of `events.jsonl` (with out-of-line payloads from `payloads/`) and the
version table from `state/versions.jsonl`. This reads the zip and nothing else; it does not check
digests, the chain or the signature, which is `rb-verify`'s job.
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final, cast

from rippleback.closure.events import WriteOp
from rippleback.closure.refs import InvalidRefError, check_ref
from rippleback.closure.view import VersionMeta

_OPS: Final[frozenset[str]] = frozenset({"create", "update", "delete"})


class BundleError(ValueError):
    """An exported bundle cannot be read as a view."""


def read_bundle(path: Path) -> tuple[list[Mapping[str, object]], list[VersionMeta]]:
    """The event bodies and the version table of a bundle zip."""
    try:
        with zipfile.ZipFile(path) as bundle:
            names = set(bundle.namelist())
            if "events.jsonl" not in names:
                raise BundleError(f"{path}: no events.jsonl")
            bodies: list[Mapping[str, object]] = []
            for number, body in _jsonl(bundle, "events.jsonl", path):
                ref = body.get("payload_ref")
                if ref is not None:
                    member = _payload_member(ref)
                    if member not in names:
                        raise BundleError(f"{path}: missing {member} for line {number}")
                    body = {**body, "payload": json.loads(bundle.read(member))}
                bodies.append(body)
            versions: list[VersionMeta] = []
            if "state/versions.jsonl" in names:
                for number, line in _jsonl(bundle, "state/versions.jsonl", path):
                    versions.append(version_meta(line, f"{path}: versions line {number}"))
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError(f"{path}: {exc}") from exc
    return bodies, versions


def version_meta(row: Mapping[str, object], where: str = "version table") -> VersionMeta:
    """One version-table row, from a test vector's `versions` entry or a `state/versions.jsonl`
    line (bundle.md section 3). Revision 2 lines carry `op`; for an older line without it, a null
    `value` is a delete, a null `prev_version_id` a create, anything else an update."""
    try:
        version_id = check_ref(row.get("version_id"), "version")
    except InvalidRefError as exc:
        raise BundleError(f"{where}: {exc}") from exc
    record_key, table = row.get("record_key"), row.get("table")
    if not isinstance(record_key, str) or not record_key:
        raise BundleError(f"{where}: record_key must be a non-empty string")
    if not isinstance(table, str) or not table:
        raise BundleError(f"{where}: table must be a non-empty string")
    op = row.get("op")
    if op is None and "value" in row:
        op = (
            "delete"
            if row["value"] is None
            else "create"
            if row.get("prev_version_id") is None
            else "update"
        )
    if op not in _OPS:
        raise BundleError(f"{where}: op must be create, update or delete, got {op!r}")
    writer = row.get("writer_event_seq")
    if writer is not None and (
        not isinstance(writer, int) or isinstance(writer, bool) or writer < 1
    ):
        raise BundleError(f"{where}: writer_event_seq must be null or an integer >= 1")
    epoch = row.get("epoch", 0)
    if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 0:
        raise BundleError(f"{where}: epoch must be an integer >= 0")
    return VersionMeta(version_id, record_key, table, cast(WriteOp, op), writer, epoch)


def _jsonl(bundle: zipfile.ZipFile, name: str, path: Path) -> list[tuple[int, dict[str, object]]]:
    rows: list[tuple[int, dict[str, object]]] = []
    for number, line in enumerate(bundle.read(name).decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise BundleError(f"{path}: {name} line {number} is not an object")
        rows.append((number, row))
    return rows


def _payload_member(ref: object) -> str:
    if not isinstance(ref, str) or not ref:
        raise BundleError(f"payload_ref must be a non-empty string, got {ref!r}")
    name = ref.removeprefix("payloads/").removesuffix(".json")
    return f"payloads/{name}.json"
