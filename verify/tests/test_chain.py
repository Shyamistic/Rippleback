"""Chain vectors exercise the RFC 8785 number encoding used by D00-01."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rb_verify.canonical import sha256_jcs

ROOT = Path(__file__).parents[2]


def test_event_fixture_uses_rfc8785_for_one_point_zero() -> None:
    events: Any = json.loads(
        (ROOT / "contracts" / "fixtures" / "events" / "incident_inc_0007.json").read_text(
            encoding="utf-8"
        )
    )
    event = events[6]
    assert event["payload"]["root_candidates"][0]["score"] == 1.0
    assert sha256_jcs(event["payload"]) == event["payload_hash"]
    assert sha256_jcs({"score": 1.0}) == sha256_jcs({"score": 1})
