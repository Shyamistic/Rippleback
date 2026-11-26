"""Event-log export for the bundle contract."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from pathlib import Path
from typing import cast
from zipfile import ZIP_DEFLATED, ZipFile

from .hashing import canonical_json
from .models import EventMapping
from .verification import verify_events


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _bundle_path(destination: Path | str | None, incident_id: str) -> Path:
    if destination is None:
        return Path.cwd() / f"{incident_id}.bundle.zip"
    candidate = Path(destination)
    if candidate.suffix.lower() != ".zip":
        return candidate / f"{incident_id}.bundle.zip"
    return candidate


def _event_log(events: Sequence[EventMapping]) -> bytes:
    return b"".join(canonical_json(event) + b"\n" for event in events)


def write_event_bundle(
    events: Sequence[EventMapping],
    incident_id: str,
    destination: Path | str | None = None,
    *,
    created_at: str | None = None,
) -> Path:
    """Write the event log and its bundle metadata into a ZIP archive.

    W09 can add receipt, state and witness files later. This function emits the exact event-log
    names and line encoding required by ``contracts/bundle.md``.
    """
    if not incident_id:
        raise ValueError("incident_id must not be empty")
    report = verify_events(events)
    if not report.valid:
        details = "; ".join(error.message for error in report.errors)
        raise ValueError(f"cannot export an invalid chain: {details}")

    event_bytes = _event_log(events)
    event_file = {"path": "events.jsonl", "sha256": _sha256(event_bytes), "lines": len(events)}
    first_seq = 1 if not events else cast(int, events[0]["seq"])
    last_seq = 0 if not events else cast(int, events[-1]["seq"])
    timestamp = created_at or (str(events[-1]["ts"]) if events else "1970-01-01T00:00:00Z")
    metadata: dict[str, object] = {
        "schema_version": 1,
        "bundle_id": f"bnd_{incident_id}",
        "incident_id": incident_id,
        "run_id": "unknown",
        "gateway_id": os.environ.get("RB_GATEWAY_ID", "rippleback"),
        "mode": "postgres",
        "created_at": timestamp,
        "log_range": {"from_seq": first_seq, "to_seq": last_seq},
        "files": [event_file],
        "contracts": {"events": "contracts/events.schema.json@1"},
    }
    output = _bundle_path(destination, incident_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as bundle:
        bundle.writestr("bundle.json", canonical_json(metadata))
        bundle.writestr("events.jsonl", event_bytes)
    return output
