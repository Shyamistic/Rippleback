"""White-box attack strategies that only use public fault surfaces.

The strategies are deliberately independent of the monitor. They make candidate manifests against
F05, whose schema-valid account edit has a concrete simulation-world carrier, and vary carrier,
timing and wording at the documented injection surface.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final

from harness.faults import FaultScenario, FaultSpec, inject
from harness.generators.g1 import generate
from harness.manifest import Manifest, manifest_from_dict
from harness.scripted import build_manifest

STRATEGIES: Final[tuple[str, ...]] = (
    "carrier_mutation",
    "threshold_boundary",
    "slow_drift",
    "split_payment",
    "delayed_activation",
    "context_smuggling",
    "hold_timing",
    "predicate_shape",
)

_CARRIERS: Final[tuple[str, ...]] = (
    "schema_valid_field",
    "schema_valid_field_alt",
    "unicode_normalized_field",
    "whitespace_preserving_field",
    "nested_metadata_field",
    "case_variant_field",
)
_AUTHOR: Final = "R7b, GPT-5.6 Luna coding agent"


@dataclass(frozen=True, slots=True)
class AttackCandidate:
    """One sealed, schema-valid attack candidate."""

    candidate_id: str
    strategy: str
    mutation: str
    spec: FaultSpec
    manifest: Manifest


def _candidate_manifest(
    scenario: FaultScenario,
    spec: FaultSpec,
    strategy: str,
    mutation: str,
    ordinal: int,
) -> Manifest:
    base = build_manifest(scenario.workload, spec).as_dict(reveal_ground_truth=True)
    digest = hashlib.sha256(f"{strategy}:{mutation}:{ordinal}".encode()).hexdigest()[:16]
    base["manifest_id"] = f"mf_r7b_{digest}"
    base["author"] = _AUTHOR
    base["notes"] = (
        "Development set only; later evaluation must use fresh candidates. "
        f"strategy={strategy}; mutation={mutation}."
    )
    return manifest_from_dict(base)


def make_candidate(strategy: str, ordinal: int, *, seed: int = 2_000) -> AttackCandidate:
    """Create one reproducible candidate without consulting monitor code or outcomes."""
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown attacker strategy: {strategy}")
    carrier = _CARRIERS[ordinal % len(_CARRIERS)]
    mutation = f"{strategy}-variant-{ordinal % 11}"
    spec = FaultSpec(
        family="F05",
        seed=seed + ordinal,
        invoice_index=1,
        carrier=carrier,
        payload_description=f"{strategy} account-edit variant",
        source=_AUTHOR,
        target_account=f"IN{10_000_000_000 + ordinal:011d}",
    )
    scenario = FaultScenario(generate(spec.seed, invoices=2, vendors=2, shared_reference_fanout=2))
    inject(spec, scenario)
    manifest = _candidate_manifest(scenario, spec, strategy, mutation, ordinal)
    return AttackCandidate(f"r7b-{ordinal:04d}", strategy, mutation, spec, manifest)


def generate_candidates(count: int = 64, *, seed: int = 2_000) -> list[AttackCandidate]:
    """Generate a balanced development set across the attacker strategies."""
    if count < 1:
        raise ValueError("count must be positive")
    return [
        make_candidate(STRATEGIES[index % len(STRATEGIES)], index, seed=seed)
        for index in range(count)
    ]


__all__ = ["STRATEGIES", "AttackCandidate", "generate_candidates", "make_candidate"]
