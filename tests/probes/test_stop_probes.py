"""W22 stop probes: a few of each class in the test run; the 500-probe run is `python -m
harness.probes` (docs/STOP_PROBES.md)."""

from __future__ import annotations

import asyncio

import pytest

from harness.probes.stop import CLASSES, run_probe

SEED = 20261204
CLEAN = ("sibling_leak", "replay_double_execution", "cancellation_orphan")


@pytest.mark.parametrize("klass", CLEAN)
def test_a_correct_stop_leaves_no_violation(klass: str) -> None:
    async def run() -> list[str]:
        out: list[str] = []
        for index in range(6):
            out += (await run_probe(klass, index, seed_value=SEED))["violations"]
        return out

    assert asyncio.run(run()) == []


def test_a_client_timeout_never_lets_a_call_commit_after_the_client_quit_or_after_a_halt() -> None:
    async def run() -> list[str]:
        out: list[str] = []
        for index in range(6):
            out += (await run_probe("timeout_zombie", index, seed_value=SEED))["violations"]
        return out

    # The known finding (docs/STOP_PROBES.md) is a cancelled call that leaves an effect in the
    # outbox with no ledger event; a commit after the client quit or after the halt is not allowed.
    found = [v for v in asyncio.run(run()) if "outbox with no effect_submit" not in v]
    assert found == []


@pytest.mark.parametrize("klass", ("sibling_leak", "timeout_zombie"))
def test_probes_find_a_stop_that_is_acknowledged_and_not_enforced(klass: str) -> None:
    """The mutant: containment answers and does nothing. Without this the probes could not fail."""

    async def run() -> int:
        found = 0
        for index in range(40):  # timing-driven: a loaded machine can need more than 8 tries
            result = await run_probe(klass, index, seed_value=SEED, mutant=True)
            found += len(result["violations"])
            if found:
                break
        return found

    assert asyncio.run(run()) > 0


def test_there_are_four_classes() -> None:
    assert len(CLASSES) == 4
