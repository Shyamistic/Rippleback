"""W11/W13 cascade comparison integration points."""

from __future__ import annotations

import json
from pathlib import Path

from baselines.strategies import AgentOnlyUndo, Incident
from tests.baselines.test_b1_b2 import FixtureView

EVENTS = Path(__file__).resolve().parents[2] / "contracts/fixtures/events/incident_inc_0007.json"


def test_agent_only_undo_fails_for_cascade() -> None:
    events = [
        event for event in json.loads(EVENTS.read_text(encoding="utf-8")) if event["seq"] <= 7
    ]
    plan = AgentOnlyUndo().plan(
        Incident("incident_inc_0007", "run", ("t_vm1",), 1, 7, (1, 7)), FixtureView(events)
    )
    # B1 only undoes vendor_master. The payment, ledger entry, and report remain wrong.
    assert len([step for step in plan.steps if step.kind in {"restore", "tombstone"}]) == 1
    assert {"version:v_pmt1", "version:v_led1", "version:v_rep1"}.isdisjoint(plan.touched_refs)


def test_rb_check_passes_for_cascade_after_w08() -> None:
    """W08 supplies the Rippleback bundle and executor."""
    import pytest

    pytest.skip("needs W08")
