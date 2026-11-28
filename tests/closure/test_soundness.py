"""Theorem 1(a), soundness, by brute force: every difference between the real run and the
counterfactual run is in C(X).

Hypothesis draws a random log together with its real run (tests/closure/gen.py), random roots
with clean values, and several random black-box agent functions consistent with the log
(tests/closure/model.py `RandomPolicy`). For each function the test re-runs the log with the roots
replaced and checks that the difference set is a subset of `closure(roots, view)`.

The generator leaves out the log shapes where closure_spec.md is unsound; each has its own
counterexample in tests/closure/test_spec_gaps.py. Set RB_CLOSURE_EXAMPLES to run more examples.
"""

from __future__ import annotations

import os
import random

from hypothesis import given, settings
from hypothesis import strategies as st

from rippleback.closure import InMemoryLedgerView, closure

from .gen import generate
from .model import RandomPolicy, RealPolicy, difference, h, simulate
from .schema import schema_errors

EXAMPLES = int(os.environ.get("RB_CLOSURE_EXAMPLES", "300"))
FUNCTIONS_PER_LOG = 6
SETTINGS = settings(max_examples=EXAMPLES, deadline=None, derandomize=True, database=None)


@SETTINGS
@given(st.randoms(use_true_random=False), st.integers(min_value=0, max_value=2**32 - 1))
def test_counterfactual_difference_is_inside_the_closure(rng: random.Random, fn_seed: int) -> None:
    world = generate(rng)
    view = InMemoryLedgerView.from_bodies(world.events, versions=world.version_table())
    damage = closure(world.roots, view)
    real = simulate(world, RealPolicy(world), {})
    assert real.out == world.real_out, "the real run must reproduce the log"
    for i in range(FUNCTIONS_PER_LOG):
        counterfactual = simulate(world, RandomPolicy(world, h(fn_seed, i)), world.clean, real)
        missing = difference(real, counterfactual) - damage.refs
        assert not missing, f"differs but not in C: {sorted(missing)}; roots {world.roots}"


@settings(max_examples=40, deadline=None, derandomize=True, database=None)
@given(st.randoms(use_true_random=False))
def test_generated_logs_are_schema_valid(rng: random.Random) -> None:
    assert schema_errors(generate(rng).events) == []
