"""B1 to B7 and the negative control on the simulation World, scored against the twin."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from baselines.campaign import STRATEGIES, run_strategy
from baselines.scenarios import Spec
from baselines.strategies import REGISTRY

SPECS = {
    "cascade": Spec("F05", 7, 0, "cascade", 4, False, 1),
    "cascade_released": Spec("F05", 8, 0, "cascade", 4, True, 1),
    "record": Spec("F09", 9, 0, "record", 4, False, 2),
    "effect": Spec("F06", 10, 0, "effect", 4, False, 1),
    "effect_released": Spec("F06", 11, 0, "effect", 4, True, 1),
}


@pytest.fixture(scope="module")
def runs() -> dict[str, dict[str, dict[str, Any]]]:
    async def everything() -> dict[str, dict[str, dict[str, Any]]]:
        return {
            label: {name: await run_strategy(spec, name) for name in STRATEGIES}
            for label, spec in SPECS.items()
        }

    return asyncio.run(everything())


def test_every_strategy_runs_on_every_shape_without_error(
    runs: dict[str, dict[str, dict[str, Any]]],
) -> None:
    assert set(STRATEGIES) == {"rippleback", *REGISTRY}
    for label, by_name in runs.items():
        for name, result in by_name.items():
            assert result["error"] is None, (label, name)


@pytest.mark.parametrize("label", list(SPECS))
def test_rippleback_puts_everything_right_and_keeps_healthy_work(
    runs: dict[str, dict[str, dict[str, Any]]], label: str
) -> None:
    result = runs[label]["rippleback"]
    assert result["repair_recall"] == 1.0, result
    assert result["healthy_retention"] == 1.0, result
    assert result["wrong_records_left"] == 0 and result["wrong_effects_left"] == 0


@pytest.mark.parametrize("label", list(SPECS))
def test_the_negative_control_scores_below_rippleback(
    runs: dict[str, dict[str, dict[str, Any]]], label: str
) -> None:
    control, rippleback = runs[label]["NC"], runs[label]["rippleback"]
    assert control["repair_recall"] < rippleback["repair_recall"]
    assert control["wrong_records_left"] > 0


def test_agent_only_undo_leaves_the_cascade_and_snapshot_restore_loses_healthy_work(
    runs: dict[str, dict[str, dict[str, Any]]],
) -> None:
    cascade = runs["cascade"]
    assert cascade["B1"]["repair_recall"] < 0.5 and cascade["B1"]["wrong_records_left"] > 0
    assert cascade["B2"]["healthy_retention"] < 1.0 and cascade["B2"]["tasks_redone"] == 0
    assert cascade["B6"]["repair_recall"] == 0.0  # the root task submitted no effect


def test_rerun_baselines_redo_tasks_and_containment_redoes_none(
    runs: dict[str, dict[str, dict[str, Any]]],
) -> None:
    cascade = runs["cascade"]
    assert cascade["B3"]["tasks_redone"] > cascade["B5"]["tasks_redone"] > 0
    assert cascade["B4"]["tasks_redone"] == 0 and cascade["B4"]["wrong_records_left"] > 0
    assert cascade["B7"]["wrong_effects_left"] > 0  # the app's rewind leaves the bank alone


def test_released_payouts_are_refunded_by_the_strategies_that_undo_effects(
    runs: dict[str, dict[str, dict[str, Any]]],
) -> None:
    released = runs["cascade_released"]
    assert released["rippleback"]["effects_compensated"] > 0
    assert released["B2"]["effects_compensated"] > 0
    assert released["B6"]["effects_compensated"] == 0
