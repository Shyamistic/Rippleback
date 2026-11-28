"""Theorem 1(a), soundness, by brute force: every difference between the real run and the
counterfactual run is in C(X), over the commission-fault class (assumption A10).

Hypothesis draws a random log together with its real run (tests/closure/gen.py), random roots
with clean values (record versions written in the log or seeded before it, documents, messages,
configurations, queue items, effects and task roots), and several random black-box agent
functions consistent with the log (tests/closure/model.py `RandomPolicy`). For each function the
test re-runs the log with the roots replaced and checks that the difference set is a subset of
`closure(roots, view)`.

The generator covers every shape revision 2 of closure_spec.md claims soundness for: predicates on
immutable, mutable and mixed fields over tables with creates and deletes (R4(b), X11, X12, X16),
seeded version roots read through the version table (X17), writes whose base read is not logged
(R3(c), X14), and task roots (R5(a), X13). The counterfactual runs the same skeleton, so a fault
changes values, including whether a record version exists, but never which events happen: that is
assumption A10. Omissions are outside it by definition (tests/closure/test_spec_gaps.py).
Set RB_CLOSURE_EXAMPLES to run more examples.
"""

from __future__ import annotations

import os
import random
from collections.abc import Callable, Sequence

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rippleback.closure import InMemoryLedgerView, TaskOutput, VersionSite, closure

from .gen import SOUNDNESS, generate
from .model import RandomPolicy, RealPolicy, World, difference, h, simulate
from .schema import schema_errors

EXAMPLES = int(os.environ.get("RB_CLOSURE_EXAMPLES", "300"))
FUNCTIONS_PER_LOG = 6
SETTINGS = settings(max_examples=EXAMPLES, deadline=None, derandomize=True, database=None)


@SETTINGS
@given(st.randoms(use_true_random=False), st.integers(min_value=0, max_value=2**32 - 1))
def test_counterfactual_difference_is_inside_the_closure(rng: random.Random, fn_seed: int) -> None:
    world = generate(rng, SOUNDNESS)
    view = InMemoryLedgerView.from_bodies(world.events, versions=world.version_table())
    damage = closure(world.roots, view)
    real = simulate(world, RealPolicy(world), {})
    assert real.out == world.real_out, "the real run must reproduce the log"
    for i in range(FUNCTIONS_PER_LOG):
        policy = RandomPolicy(world, h(fn_seed, i))
        counterfactual = simulate(world, policy, world.clean, real, world.root_tasks)
        missing = difference(real, counterfactual) - damage.refs
        assert not missing, f"differs but not in C: {sorted(missing)}; roots {world.roots}"


@settings(max_examples=40, deadline=None, derandomize=True, database=None)
@given(st.randoms(use_true_random=False))
def test_generated_logs_are_schema_valid(rng: random.Random) -> None:
    assert schema_errors(generate(rng, SOUNDNESS).events) == []


class _NoBaseEdge(InMemoryLedgerView):
    def writes_based_on(self, ref: str) -> Sequence[TaskOutput]:
        return ()


class _UpdatesOnly(InMemoryLedgerView):
    def version_site(self, ref: str) -> VersionSite | None:
        site = super().version_site(ref)
        return None if site is None else VersionSite(site.table, site.write_seq, "update")


def _view(cls: type[InMemoryLedgerView], world: World) -> InMemoryLedgerView:
    return cls.from_bodies(world.events, versions=world.version_table())


MUTANTS: dict[str, Callable[[World], tuple[InMemoryLedgerView, tuple[str, ...]]]] = {
    "without R3(c), the base-version edge": lambda w: (_view(_NoBaseEdge, w), w.roots),
    "without R4(b) for creates and deletes": lambda w: (_view(_UpdatesOnly, w), w.roots),
    "without R5(a), task roots": lambda w: (
        _view(InMemoryLedgerView, w),
        tuple(root for root in w.roots if not root.startswith("task:")),
    ),
}


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_the_oracle_catches_a_closure_missing_one_revision_2_rule(mutant: str) -> None:
    """The soundness oracle is not vacuous: a closure without one of the rules revision 2 added
    is unsound on some generated world, and the brute force finds it."""
    for seed in range(400):
        world = generate(random.Random(seed), SOUNDNESS)
        view, roots = MUTANTS[mutant](world)
        damage = closure(roots, view)
        real = simulate(world, RealPolicy(world), {})
        for i in range(FUNCTIONS_PER_LOG):
            policy = RandomPolicy(world, h(seed, i))
            counterfactual = simulate(world, policy, world.clean, real, world.root_tasks)
            if difference(real, counterfactual) - damage.refs:
                return
    pytest.fail(f"no counterexample {mutant} in 400 worlds: the oracle is too weak")
