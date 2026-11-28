"""Theorem 1(b), minimality: for every member o of C(X) there are agent functions consistent with
the log under which o differs in the counterfactual run.

For each member the test builds a witness (tests/closure/witness.py), re-runs the log under it
and checks that the member is in the difference set. A member no witness can change would be
over-taint; the shapes where closure_spec.md over-taints are left out of the generator and shown
in tests/closure/test_spec_gaps.py.
"""

from __future__ import annotations

import os
import random

from hypothesis import given, settings
from hypothesis import strategies as st

from rippleback.closure import InMemoryLedgerView, closure

from .gen import generate
from .model import RealPolicy, simulate
from .witness import unwitnessed

EXAMPLES = int(os.environ.get("RB_CLOSURE_EXAMPLES", "300"))


@settings(max_examples=EXAMPLES, deadline=None, derandomize=True, database=None)
@given(st.randoms(use_true_random=False))
def test_every_member_has_a_witness(rng: random.Random) -> None:
    world = generate(rng)
    view = InMemoryLedgerView.from_bodies(world.events, versions=world.version_table())
    damage = closure(world.roots, view)
    real = simulate(world, RealPolicy(world), {})
    assert unwitnessed(world, damage, real) == [], f"roots {world.roots}"
