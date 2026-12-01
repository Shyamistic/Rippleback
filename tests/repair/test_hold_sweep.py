"""W19 acceptance: an H sweep in the simulation reproduces Theorem 3's predicted count.

Every point runs the real gateway, store, effect server and outbox, with the real containment fence
as the release gate (`rippleback.repair.hold_sweep`). Latencies are drawn, not measured on a
monitor, so this checks the hold-window mechanism and the calculator, not detection quality.
"""

from __future__ import annotations

import asyncio
import math
import random

from rippleback.effects.theorem3 import count_interval, exponential_survival, size_hold
from rippleback.repair.hold_sweep import draw_latencies, run_point, sweep

N, MEAN, RATE, SEED = 40, 10.0, 1 / 9, 7
HOLDS = (5.0, 15.0, 30.0)


def test_the_released_count_is_exactly_the_number_of_latencies_above_h() -> None:
    points = asyncio.run(sweep(N, mean=MEAN, rate=RATE, seed=SEED, holds=HOLDS))
    for point in points:
        assert point.observed == point.exact, point
        assert point.per_effect_matches, point  # the same effects, not only the same number
        assert point.still_held == N - point.observed


def test_the_observed_count_lies_in_the_predicted_interval_at_every_h() -> None:
    points = asyncio.run(sweep(N, mean=MEAN, rate=RATE, seed=SEED, holds=HOLDS))
    assert [p.hold_s for p in points] == list(HOLDS)
    for point in points:
        want = N * math.exp(-point.hold_s / MEAN)
        assert point.predicted == want
        assert (point.low, point.high) == count_interval(
            N, exponential_survival(point.hold_s, MEAN)
        )
        assert point.within, point


def test_a_longer_window_never_releases_more() -> None:
    points = asyncio.run(sweep(N, mean=MEAN, rate=RATE, seed=SEED, holds=(2.0, 8.0, 20.0, 60.0)))
    counts = [p.observed for p in points]
    assert counts == sorted(counts, reverse=True)
    assert counts[0] > counts[-1]


def test_a_latency_equal_to_the_window_is_covered_in_time() -> None:
    latencies = [12.0, 12.0, 12.0000001]
    point = asyncio.run(run_point(latencies, 12.0, rate=0.1, mean=MEAN))
    assert point.observed == 1 == point.exact


def test_a_window_sized_by_the_calculator_leaves_few_effects_unprotected() -> None:
    rng = random.Random(11)
    calibration = [rng.expovariate(1 / MEAN) for _ in range(99)]
    sizing = size_hold(calibration, 0.05)
    assert sizing.feasible
    latencies = draw_latencies(N, MEAN, SEED + 1)
    point = asyncio.run(run_point(latencies, sizing.hold, rate=RATE, mean=MEAN))
    assert point.observed == point.exact
    assert point.observed <= 0.05 * N + 3 * math.sqrt(0.05 * 0.95 * N) + 1
