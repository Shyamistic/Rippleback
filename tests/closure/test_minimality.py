"""Theorem 1(b), minimality: for every member o of C(X) there are agent functions consistent with
the log under which o differs in the counterfactual run.

For each member the test builds a witness (tests/closure/witness.py), re-runs the log under it
and checks that the member is in the difference set. The witness uses the world's own predicate
constants and record values, so the generator keeps to the shapes where that is enough
(`gen.MINIMALITY`): it includes task roots, seeded roots, tainted creates under immutable-field
queries (X11) and every R1-R4 edge kind. Revision 2 claims minimality only at the granularity of
the view (closure_spec.md section 1): for a mixed predicate (X16), an immutable-field query after
a tainted delete, or a base edge without a logged read, the witness would also have to choose
constants and values, and those cases are argued in `theory.tex`, not tested here.
"""

from __future__ import annotations

import os
import random

from hypothesis import given, settings
from hypothesis import strategies as st

from rippleback.closure import InMemoryLedgerView, closure

from .gen import MINIMALITY, generate
from .model import RealPolicy, simulate
from .witness import unwitnessed

EXAMPLES = int(os.environ.get("RB_CLOSURE_EXAMPLES", "300"))


@settings(max_examples=EXAMPLES, deadline=None, derandomize=True, database=None)
@given(st.randoms(use_true_random=False))
def test_every_member_has_a_witness(rng: random.Random) -> None:
    world = generate(rng, MINIMALITY)
    view = InMemoryLedgerView.from_bodies(world.events, versions=world.version_table())
    damage = closure(world.roots, view)
    real = simulate(world, RealPolicy(world), {})
    assert unwitnessed(world, damage, real) == [], f"roots {world.roots}"
