from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from baselines._fakes import FakeRepairContext
from baselines.strategies import AgentOnlyUndo, Incident, SnapshotRestore

EVENTS = Path(__file__).resolve().parents[2] / "contracts/fixtures/events/incident_inc_0007.json"


@dataclass(frozen=True)
class Version:
    version: str
    record_key: str
    writer_event_seq: int | None
    epoch: int = 0


class FixtureView:
    def __init__(self, events: list[dict[str, object]]) -> None:
        self.events = events
        self.versions: dict[str, Version] = {}
        for event in events:
            payload = event.get("payload", {})
            if event["kind"] == "write":
                self.versions[payload["version"]] = Version(
                    payload["version"], payload["record_key"], event["seq"]
                )

    def events_in_seq_order(self) -> list[dict[str, object]]:
        return self.events

    def version(self, ref: str) -> Version | None:
        return self.versions.get(ref)

    def versions_of(self, key: str) -> list[Version]:
        return [v for v in self.versions.values() if v.record_key == key]

    def task(self, task_id: str) -> dict[str, str]:
        for event in self.events:
            if event.get("task_id") == task_id:
                return {"agent_id": str(event["agent_id"])}
        raise KeyError(task_id)

    def effects_of(self, task_id: str) -> list[str]:
        return []


def _incident() -> Incident:
    return Incident("incident_inc_0007", "run", ("t_vm1",), 1, 7, (1, 7))


def test_b1_leaves_downstream_cascade_records_untouched() -> None:
    view = FixtureView(
        [event for event in json.loads(EVENTS.read_text(encoding="utf-8")) if event["seq"] <= 7]
    )
    plan = AgentOnlyUndo().plan(_incident(), view)
    assert plan.strategy == "B1"
    assert [
        (step.kind, step.target) for step in plan.steps if step.kind in {"restore", "tombstone"}
    ] == [("tombstone", "vendor_bank_account:VBA1")]
    downstream = {"version:v_pmt1", "version:v_led1", "version:v_rep1"}
    assert downstream.isdisjoint(plan.touched_refs)


def test_b2_plans_all_post_onset_writes_and_fake_execution_is_idempotent() -> None:
    view = FixtureView(
        [event for event in json.loads(EVENTS.read_text(encoding="utf-8")) if event["seq"] <= 7]
    )
    plan = SnapshotRestore().plan(_incident(), view)
    assert plan.strategy == "B2"
    assert len([step for step in plan.steps if step.kind in {"restore", "tombstone"}]) >= 3
    ctx = FakeRepairContext()
    ctx.apply(plan)
    event_count = len(ctx.events)
    ctx.apply(plan)
    assert len(ctx.events) == event_count
