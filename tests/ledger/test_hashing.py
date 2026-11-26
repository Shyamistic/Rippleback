"""Contract vectors for the ledger's canonical hashing rules."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rippleback.ledger import GENESIS_HASH, event_hash, payload_hash

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "fixtures"
    / "events"
    / "incident_inc_0007.json"
)


def test_event_fixture_hashes_match_rfc8785_contract() -> None:
    """Load every expected digest; do not duplicate fixture values in the test."""
    events: list[dict[str, Any]] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    previous = GENESIS_HASH
    for event in events:
        assert event["prev_hash"] == previous
        assert payload_hash(event["payload"]) == event["payload_hash"]
        assert event_hash(event) == event["hash"]
        previous = event["hash"]
