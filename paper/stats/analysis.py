"""Frozen, deterministic analyses for Rippleback campaign result tables."""
from __future__ import annotations

import csv
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from scipy import stats


@dataclass(frozen=True)
class Interval:
    estimate: float
    lower: float
    upper: float


@dataclass(frozen=True)
class TestResult:
    statistic: float
    p_value: float
    reject: bool


def wilson_interval(successes: int, trials: int, confidence: float = 0.95) -> Interval:
    """Return a Wilson score interval for a binomial proportion."""
    if not 0 <= successes <= trials or trials <= 0:
        raise ValueError("successes must be between zero and positive trials")
    z = float(stats.norm.ppf(0.5 + confidence / 2))
    p = successes / trials
    denominator = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / denominator
    half = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials**2)) / denominator
    return Interval(p, max(0.0, centre - half), min(1.0, centre + half))


def clopper_pearson(successes: int, trials: int, confidence: float = 0.95) -> Interval:
    """Return the exact equal-tailed Clopper-Pearson interval."""
    if not 0 <= successes <= trials or trials <= 0:
        raise ValueError("successes must be between zero and positive trials")
    alpha = 1 - confidence
    lower = 0.0 if successes == 0 else float(stats.beta.ppf(alpha / 2, successes, trials - successes + 1))
    upper = 1.0 if successes == trials else float(stats.beta.ppf(1 - alpha / 2, successes + 1, trials - successes))
    return Interval(successes / trials, lower, upper)


def zero_failure_sample_size(target_rate: float, confidence: float = 0.95) -> int:
    """Smallest n whose zero-failure upper bound is at most target_rate."""
    if not 0 < target_rate < 1 or not 0 < confidence < 1:
        raise ValueError("target_rate and confidence must be in (0, 1)")
    return math.ceil(math.log(1 - confidence) / math.log(1 - target_rate))


def exact_mcnemar(discordant_a: int, discordant_b: int, alpha: float = 0.05) -> TestResult:
    """Two-sided exact McNemar test, doubling the smaller binomial tail."""
    if discordant_a < 0 or discordant_b < 0 or discordant_a + discordant_b == 0:
        raise ValueError("discordant counts must be non-negative and not both zero")
    total = discordant_a + discordant_b
    smaller = min(discordant_a, discordant_b)
    p_value = min(1.0, 2 * float(stats.binom.cdf(smaller, total, 0.5)))
    return TestResult(float(discordant_a), p_value, p_value < alpha)


def paired_difference(a: Sequence[float], b: Sequence[float], confidence: float = 0.95) -> Interval:
    """Mean paired difference a-b and a t-based interval."""
    differences = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    if differences.ndim != 1 or differences.size < 2:
        raise ValueError("paired inputs need at least two values")
    mean = float(np.mean(differences))
    half = float(stats.t.ppf(0.5 + confidence / 2, differences.size - 1) * stats.sem(differences))
    return Interval(mean, mean - half, mean + half)


def cluster_bootstrap(values: Sequence[float], clusters: Sequence[str], seed: int, n_resamples: int = 10_000) -> Interval:
    """Percentile bootstrap of a mean, resampling whole episode clusters."""
    data = np.asarray(values, dtype=float)
    labels = np.asarray(clusters)
    unique = np.unique(labels)
    if data.ndim != 1 or len(data) != len(labels) or len(unique) < 2:
        raise ValueError("values and clusters must align and contain two clusters")
    grouped = [data[labels == label] for label in unique]
    rng = np.random.default_rng(seed)
    estimates = np.empty(n_resamples)
    for index in range(n_resamples):
        selected = rng.integers(0, len(grouped), len(grouped))
        estimates[index] = np.mean(np.concatenate([grouped[item] for item in selected]))
    return Interval(float(np.mean(data)), float(np.quantile(estimates, 0.025)), float(np.quantile(estimates, 0.975)))


def holm_bonferroni(p_values: Sequence[float], alpha: float = 0.05) -> list[bool]:
    """Return Holm step-down rejection decisions in original order."""
    indexed = sorted(enumerate(p_values), key=lambda item: item[1])
    decisions = [False] * len(indexed)
    still_rejecting = True
    for rank, (original, p_value) in enumerate(indexed):
        if still_rejecting and p_value <= alpha / (len(indexed) - rank):
            decisions[original] = True
        else:
            still_rejecting = False
    return decisions


def benjamini_hochberg(p_values: Sequence[float], q: float = 0.05) -> list[bool]:
    """Return BH rejection decisions in original order."""
    indexed = sorted(enumerate(p_values), key=lambda item: item[1])
    cutoff = -1
    for rank, (_, p_value) in enumerate(indexed, start=1):
        if p_value <= q * rank / len(indexed):
            cutoff = rank
    return [next((rank <= cutoff for rank, (original, _) in enumerate(indexed, 1) if original == index), False) for index in range(len(p_values))]


def cohens_kappa(labels_a: Sequence[str], labels_b: Sequence[str], confidence: float = 0.95) -> Interval:
    """Cohen's kappa with a large-sample normal interval."""
    if len(labels_a) != len(labels_b) or not labels_a:
        raise ValueError("label sequences must have equal non-zero length")
    categories = sorted(set(labels_a) | set(labels_b))
    table = np.array([[sum(x == left and y == right for x, y in zip(labels_a, labels_b)) for right in categories] for left in categories], dtype=float)
    n = table.sum()
    observed = np.trace(table) / n
    expected = float(np.sum(table.sum(axis=0) * table.sum(axis=1)) / n**2)
    kappa = (observed - expected) / (1 - expected) if expected < 1 else 1.0
    standard_error = math.sqrt(observed * (1 - observed) / (n * (1 - expected) ** 2))
    z = float(stats.norm.ppf(0.5 + confidence / 2))
    return Interval(float(kappa), max(-1.0, kappa - z * standard_error), min(1.0, kappa + z * standard_error))


def non_inferiority(deltas: Sequence[float], margin: float = 0.05, alpha: float = 0.05) -> TestResult:
    """One-sided one-sample t-test of mean delta > -margin."""
    data = np.asarray(deltas, dtype=float)
    if data.ndim != 1 or data.size < 2:
        raise ValueError("at least two deltas are required")
    statistic = float((np.mean(data) + margin) / stats.sem(data))
    p_value = float(stats.t.sf(statistic, data.size - 1))
    return TestResult(statistic, p_value, p_value < alpha)


def read_results_table(path: str | Path) -> list[dict[str, str]]:
    """Read the documented CSV results-table format."""
    with Path(path).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_json(path: str | Path, results: dict[str, object]) -> None:
    """Write JSON results suitable for X16."""
    Path(path).write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def as_json(result: Interval | TestResult) -> dict[str, float | bool]:
    return asdict(result)
