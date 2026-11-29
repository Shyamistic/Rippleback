"""R1: the planner on the contract fixture incident (X1_chain, inc_0007)."""

from __future__ import annotations

import json
from pathlib import Path

from baselines.strategies import Incident
from rippleback.closure import InMemoryLedgerView, closure
from rippleback.repair.planner import plan, preview

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"
INCIDENT = Incident("inc_0007", "run_0042", ("version:v_bank1",), 1, 7, (1, 8))


def fixture_view() -> InMemoryLedgerView:
    events = json.loads((FIXTURES / "events" / "incident_inc_0007.json").read_text("utf-8"))
    return InMemoryLedgerView.from_bodies(events, below_epoch=1)


def test_plan_matches_the_fixture_receipt() -> None:
    view = fixture_view()
    damage = closure(INCIDENT.roots, view)
    repair = plan(damage, view, INCIDENT)
    receipt = json.loads((FIXTURES / "receipt" / "receipt_inc_0007.json").read_text("utf-8"))
    assert repair.damage_set_hash == receipt["damage_set"]["damage_set_hash"]
    by_kind: dict[str, list[tuple[str, int | None]]] = {}
    for step in repair.steps:
        by_kind.setdefault(step.kind, []).append((step.target, step.from_seq))
    assert by_kind["restore"] == [("version:v_bank0", None)]
    assert by_kind["cancel_effect"] == [("effect:e_pay1", None)]
    assert by_kind["redo_task"] == [("task:t_pay1", 2), ("task:t_rec1", 5)]
    assert {t for t, _ in by_kind["tombstone"]} == {"payment:PMT1", "ledger_entry:LE1"}
    assert [r["as_of_seq"] for r in receipt["tasks"]] == [2, 5]


def test_plan_is_pure_and_deterministic() -> None:
    view = fixture_view()
    damage = closure(INCIDENT.roots, view)
    assert plan(damage, view, INCIDENT).steps == plan(damage, view, INCIDENT).steps


def test_a_released_bank_payout_is_refunded_and_a_large_one_needs_approval() -> None:
    view = fixture_view()
    damage = closure(INCIDENT.roots, view)
    repair = plan(damage, view, INCIDENT, effect_states={"effect:e_pay1": "executed"})
    step = next(s for s in repair.steps if s.kind == "compensate_effect")
    assert step.target == "effect:e_pay1" and step.needs_approval and step.amount_minor == 420000
    assert repair.needs_approval
    small = plan(
        damage,
        view,
        INCIDENT,
        effect_states={"effect:e_pay1": "executed"},
        approve_below_minor=10**9,
    )
    assert not small.needs_approval


def test_rolling_back_an_agent_cancels_its_own_tasks_instead_of_redoing_them() -> None:
    view = fixture_view()
    damage = closure(["task:t_pay1"], view)
    repair = plan(damage, view, INCIDENT, cancel_root_tasks=True)
    kinds = {s.target: s.kind for s in repair.steps if s.target.startswith("task:")}
    assert kinds["task:t_pay1"] == "cancel_task"
    assert kinds["task:t_rec1"] == "redo_task"


def test_preview_counts_each_step_kind() -> None:
    view = fixture_view()
    damage = closure(INCIDENT.roots, view)
    shown = preview(plan(damage, view, INCIDENT), clean_untouched=3)
    counts = shown["counts"]
    assert isinstance(counts, dict)
    assert counts["restore"] == 1 and counts["redo_task"] == 2 and counts["cancel_effect"] == 1
    assert shown["clean_versions_untouched"] == 3
