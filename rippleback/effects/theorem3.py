"""The Theorem 3 calculator (W19): what a hold window H buys, and how to size it.

Theorem 3 (paper/theory/theory.md, section 3; plan 1.5). For an effect class with hold window H, let
D_i be the time from the submission of tainted irreversible effect i until the first fence that
covers it. Effect i is released exactly when D_i > H, so

    released tainted count = sum_i 1{D_i > H}        (an identity on the injected ground truth)

and no repair can lower it, because a released effect is outside the system. Two design rules
follow, and this module computes both:

1. Prediction. If the D_i are independent draws from a distribution with survival function
   S(H) = P(D > H), the count is Binomial(n, S(H)). `predicted_released` gives its mean n*S(H) and
   `count_interval` an exact central interval, which is what an H sweep is checked against.
2. Sizing, distribution-free. Take m calibration latencies from past incidents. If the latency of
   a fresh incident is exchangeable with them, then taking H as the k-th smallest calibration
   latency with k = ceil((1 - alpha) * (m + 1)) gives P(D_new > H) <= 1 - k/(m+1) <= alpha. This
   needs m >= ceil(1/alpha) - 1 samples; with fewer, no finite H carries the guarantee and
   `size_hold` says so instead of returning a number.

Little's law (Little, 1961): at submission rate lambda the outbox holds about lambda*H effects at a
time, and throughput is unchanged. `outbox_occupancy` returns it.

Everything here is pure arithmetic on numbers (seconds); there is no clock and no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction


def released_count(latencies: Sequence[float], hold: float) -> int:
    """Sum of 1{D_i > H}: the tainted irreversible effects that escape a window of `hold`."""
    return sum(1 for d in latencies if d > hold)


def exponential_survival(hold: float, mean: float) -> float:
    """P(D > H) when D is exponential with the given mean."""
    if mean <= 0:
        raise ValueError("mean must be positive")
    return math.exp(-max(hold, 0.0) / mean)


def exponential_hold(mean: float, coverage: float) -> float:
    """The H that catches `coverage` of tainted effects when D is exponential with this mean."""
    if mean <= 0 or not 0 <= coverage < 1:
        raise ValueError("mean must be positive and coverage in [0, 1)")
    return -mean * math.log(1.0 - coverage)


def predicted_released(n_bad: int, survival: float) -> float:
    """Expected released tainted effects, n_bad * P(D > H)."""
    if n_bad < 0 or not 0 <= survival <= 1:
        raise ValueError("n_bad must be non-negative and survival in [0, 1]")
    return n_bad * survival


def outbox_occupancy(rate: float, hold: float) -> float:
    """Little's law: effects waiting in the outbox at once, lambda * H."""
    if rate < 0 or hold < 0:
        raise ValueError("rate and hold must not be negative")
    return rate * hold


def _log_pmf(n: int, p: float, k: int) -> float:
    if p <= 0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1:
        return 0.0 if k == n else -math.inf
    return (
        math.lgamma(n + 1)
        - math.lgamma(k + 1)
        - math.lgamma(n - k + 1)
        + k * math.log(p)
        + (n - k) * math.log1p(-p)
    )


def count_interval(n: int, p: float, level: float = 0.95) -> tuple[int, int]:
    """An exact central interval for Binomial(n, p): [lo, hi] holds the count with probability at
    least `level`, with at most (1 - level) / 2 of the mass below lo and at most that above hi."""
    if n < 0 or not 0 <= p <= 1 or not 0 < level < 1:
        raise ValueError("need n >= 0, p in [0, 1] and level in (0, 1)")
    tail = (1.0 - level) / 2.0
    cdf = 0.0
    lo: int | None = None
    hi = n
    for k in range(n + 1):
        cdf += math.exp(_log_pmf(n, p, k))
        if lo is None and cdf > tail:
            lo = k
        if cdf >= 1.0 - tail:
            hi = k
            break
    return (0 if lo is None else lo), hi


@dataclass(frozen=True)
class HoldSizing:
    """The result of sizing H from calibration latencies."""

    feasible: bool
    hold: float
    rank: int
    samples: int
    alpha: float
    release_bound: float
    reason: str = ""


def minimum_samples(alpha: float) -> int:
    """The fewest calibration samples for which some order statistic carries the guarantee."""
    _check_alpha(alpha)
    return max(1, math.ceil(1 / _fraction(alpha)) - 1)


def size_hold(calibration: Sequence[float], alpha: float) -> HoldSizing:
    """Size H as the ceil((1 - alpha)(m + 1))-th order statistic of the calibration latencies."""
    _check_alpha(alpha)
    ordered = sorted(float(d) for d in calibration)
    if any(d < 0 or not math.isfinite(d) for d in ordered):
        raise ValueError("calibration latencies must be finite and non-negative")
    m = len(ordered)
    k = math.ceil((1 - _fraction(alpha)) * (m + 1))
    if m == 0 or k > m:
        need = minimum_samples(alpha)
        return HoldSizing(
            False,
            math.inf,
            k,
            m,
            alpha,
            1.0,
            f"alpha={alpha} needs at least {need} calibration latencies; got {m}",
        )
    return HoldSizing(True, ordered[k - 1], k, m, alpha, 1.0 - k / (m + 1))


def _fraction(alpha: float) -> Fraction:
    return Fraction(alpha).limit_denominator(10**9)


def _check_alpha(alpha: float) -> None:
    if not 0 < alpha < 1:
        raise ValueError("alpha must be in (0, 1)")
