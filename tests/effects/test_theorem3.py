"""W19: the Theorem 3 calculator (paper/theory/theory.md section 3, plan 1.5 and 3.9)."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

import pytest

from rippleback.effects import ManualClock, MockBank, Outbox
from rippleback.effects.theorem3 import (
    count_interval,
    exponential_hold,
    exponential_survival,
    minimum_samples,
    outbox_occupancy,
    predicted_released,
    released_count,
    size_hold,
)


def test_the_released_count_is_the_number_of_latencies_above_the_window() -> None:
    latencies = [1.0, 5.0, 30.0, 30.0001, 61.0, 250.0]
    assert released_count(latencies, 30.0) == 3  # a latency equal to H is covered in time
    assert released_count(latencies, 0.0) == 6
    assert released_count(latencies, 1000.0) == 0
    assert released_count([], 30.0) == 0


def test_the_exponential_illustration_of_the_plan() -> None:
    """Plan 3.9, report 02: mean 10 s; H = 30 s catches 95.0%, 46 s 99.0%, 60 s 99.75%."""
    assert round(1 - exponential_survival(30, 10), 3) == 0.950
    assert round(1 - exponential_survival(46, 10), 3) == 0.990
    assert round(1 - exponential_survival(60, 10), 4) == 0.9975
    assert exponential_hold(10, 0.95) == pytest.approx(29.957, abs=1e-3)
    assert exponential_hold(10, 0.99) == pytest.approx(46.052, abs=1e-3)
    assert exponential_survival(exponential_hold(7.5, 0.9), 7.5) == pytest.approx(0.1)


def test_the_expected_count_is_n_times_the_survival() -> None:
    assert predicted_released(200, exponential_survival(30, 10)) == pytest.approx(
        200 * math.exp(-3)
    )
    assert predicted_released(0, 0.5) == 0
    with pytest.raises(ValueError):
        predicted_released(10, 1.5)


def test_littles_law_gives_the_outbox_occupancy() -> None:
    """200 payouts in 30 minutes and H = 60 s: about 6.7 wait at any time (plan 3.9)."""
    assert outbox_occupancy(200 / 1800, 60) == pytest.approx(6.667, abs=1e-3)
    with pytest.raises(ValueError):
        outbox_occupancy(-1, 5)


def test_the_outbox_holds_about_lambda_h_effects_at_a_time() -> None:
    clock = ManualClock(datetime(2026, 11, 30, 9, 0, tzinfo=UTC))
    rate, hold, seconds = 0.2, 40.0, 2000
    payout = {"vendor_account": "vendor-account-4", "amount_minor": 1, "currency": "USD"}
    samples: list[int] = []
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as box:
        for step in range(seconds):
            if step % int(1 / rate) == 0:
                box.submit(
                    kind="bank.payout",
                    payload={**payout, "amount_minor": step + 1},
                    idempotency_key=f"k{step}",
                    hold_for=timedelta(seconds=hold),
                )
            box.release_due()
            if step >= 200:
                samples.append(len(box.pending()))
            clock.advance(timedelta(seconds=1))
    mean = sum(samples) / len(samples)
    assert mean == pytest.approx(outbox_occupancy(rate, hold), abs=0.6)


def test_the_binomial_interval_is_exact_and_covers_at_least_its_level() -> None:
    lo, hi = count_interval(200, math.exp(-3))
    assert lo <= predicted_released(200, math.exp(-3)) <= hi
    # direct enumeration of the pmf as an independent check
    n, p = 40, 0.3
    pmf = [math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)]
    lo, hi = count_interval(n, p, 0.9)
    assert sum(pmf[lo : hi + 1]) >= 0.9
    assert sum(pmf[:lo]) <= 0.05 + 1e-12
    assert sum(pmf[hi + 1 :]) <= 0.05 + 1e-12
    # shrinking either end by one would put more than 5% of the mass outside
    assert sum(pmf[: lo + 1]) > 0.05
    assert sum(pmf[hi:]) > 0.05
    assert count_interval(10, 0.0) == (0, 0)
    assert count_interval(10, 1.0) == (10, 10)


def test_size_hold_takes_the_order_statistic_of_the_calibration_latencies() -> None:
    calibration = list(range(1, 100))  # 99 latencies: 1 .. 99 s
    sizing = size_hold(calibration, 0.05)  # k = ceil(0.95 * 100) = 95
    assert sizing.feasible
    assert (sizing.rank, sizing.samples, sizing.hold) == (95, 99, 95.0)
    assert sizing.release_bound == pytest.approx(0.05)
    shuffled = random.Random(3).sample(calibration, len(calibration))
    assert size_hold(shuffled, 0.05).hold == 95.0
    assert size_hold(calibration, 0.5).hold == 50.0  # k = ceil(0.5 * 100) = 50


def test_size_hold_refuses_when_too_few_incidents_have_been_measured() -> None:
    assert minimum_samples(0.05) == 19
    assert minimum_samples(0.1) == 9
    assert size_hold(list(range(1, 19)), 0.05).feasible is False  # 18 < 19
    just_enough = size_hold(list(range(1, 20)), 0.05)  # k = ceil(0.95 * 20) = 19 = m
    assert just_enough.feasible and just_enough.hold == 19.0
    empty = size_hold([], 0.05)
    assert not empty.feasible and math.isinf(empty.hold) and "19" in empty.reason
    with pytest.raises(ValueError):
        size_hold([1.0], 1.0)
    with pytest.raises(ValueError):
        size_hold([-1.0, 2.0], 0.5)


def test_a_window_sized_from_calibration_keeps_the_release_probability_below_alpha() -> None:
    """Exchangeable fresh incidents escape the sized window with probability at most alpha."""
    rng = random.Random(20261130)
    alpha, m, trials = 0.05, 99, 4000
    escaped = 0
    for _ in range(trials):
        calibration = [rng.expovariate(1 / 10) for _ in range(m)]
        window = size_hold(calibration, alpha).hold
        escaped += rng.expovariate(1 / 10) > window
    rate = escaped / trials
    sigma = math.sqrt(alpha * (1 - alpha) / trials)
    assert rate <= alpha + 3 * sigma
    assert rate >= alpha - 3 * sigma  # the bound is tight for continuous latencies, not loose
