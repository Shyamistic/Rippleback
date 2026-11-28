"""Bundle event-log export contract tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from rippleback.ledger import EventIn, InMemoryLedger


def test_export_contains_contract_event_log_and_digest(tmp_path: Path) -> None:
    ledger = InMemoryLedger()
    ledger.append(
        EventIn(
            ts="2026-11-27T09:00:00Z",
            agent_id="agent_a",
            task_id="task_1",
            kind="tool_result",
            payload={
                "call_id": "call_1",
                "tool": "store.get",
                "status": "ok",
                "result_hash": "0" * 64,
                "derived_from": [],
            },
        )
    )
    path = ledger.export_bundle("inc_0007", tmp_path)

    with ZipFile(path) as bundle:
        names = set(bundle.namelist())
        assert names == {"bundle.json", "events.jsonl"}
        event_bytes = bundle.read("events.jsonl")
        metadata = json.loads(bundle.read("bundle.json"))

    assert event_bytes.endswith(b"\n")
    assert metadata["log_range"] == {"from_seq": 1, "to_seq": 1}
    assert metadata["files"] == [
        {
            "path": "events.jsonl",
            "sha256": hashlib.sha256(event_bytes).hexdigest(),
            "lines": 1,
        }
    ]


def test_cli_verifies_exported_event_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = InMemoryLedger()
    ledger.append(
        {
            "ts": "2026-11-27T09:00:00Z",
            "kind": "alert",
            "payload": {
                "alert_id": "al_1",
                "signals": [{"detector": "test", "strength": "hard"}],
                "action": "hold",
            },
        }
    )
    bundle_path = ledger.export_bundle("inc_cli", tmp_path)
    with ZipFile(bundle_path) as bundle:
        events_path = tmp_path / "events.jsonl"
        events_path.write_bytes(bundle.read("events.jsonl"))

    from rippleback.ledger.cli import main

    assert main(["verify", "--events", str(events_path)]) == 0
    assert "PASS" in capsys.readouterr().out
