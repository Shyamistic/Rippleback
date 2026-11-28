"""Typed run artifacts consumed by the W11 injector and scorer."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Self


def canonical_json(value: object) -> bytes:
    """Encode JSON deterministically for synthetic run hashes.

    Ledger and receipt hashes belong to their contracts and use RFC 8785.  W11 run artifacts use
    this stable representation only for labels and local state comparisons.
    """
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )


def value_hash(value: object) -> str:
    """Return the lowercase SHA-256 hash used by synthetic state leaves."""
    return hashlib.sha256(canonical_json(value)).hexdigest()


def state_leaves(
    state: Mapping[str, Mapping[str, Mapping[str, Any]]],
    *,
    versions: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Convert a table/key/value state into bundle-shaped Merkle leaf records."""
    leaves: list[dict[str, str]] = []
    for table, records in state.items():
        for record_key, value in records.items():
            full_key = record_key if ":" in record_key else f"{table}:{record_key}"
            digest = value_hash(value)
            version_id = versions.get(full_key) if versions is not None else None
            leaves.append(
                {
                    "record_key": full_key,
                    "version_id": version_id or f"version:synthetic:{digest[:24]}",
                    "value_hash": digest,
                }
            )
    return sorted(leaves, key=lambda leaf: (leaf["record_key"], leaf["version_id"]))


@dataclass
class RunArtifact:
    """A complete, serialisable view of one faulted or clean run.

    The artifact deliberately stores no manifest labels.  A scorer receives a separately loaded,
    post-run manifest so a running monitor or agent cannot obtain ground truth through this object.
    """

    run_id: str
    seed: int
    family: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    initial_state: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    final_state: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    repaired_state: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    clean_state: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    effects: list[dict[str, Any]] = field(default_factory=list)
    tasks: list[dict[str, Any]] = field(default_factory=list)
    closure_refs: list[str] = field(default_factory=list)
    repaired_refs: list[str] = field(default_factory=list)
    clean_before: list[dict[str, str]] = field(default_factory=list)
    clean_after: list[dict[str, str]] = field(default_factory=list)
    stopwatch: dict[str, Any] = field(default_factory=dict)
    gateway_latencies_ms: list[float] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    receipt: dict[str, Any] | None = None
    twin_state: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    twin_events: list[dict[str, Any]] = field(default_factory=list)
    twin_difference: list[dict[str, Any]] = field(default_factory=list)

    @property
    def run(self) -> RunArtifact:
        """Compatibility alias used by campaign adapters."""
        return self

    def clone(self) -> RunArtifact:
        """Return an independent copy for baseline or repair comparisons."""
        return copy.deepcopy(self)

    def as_dict(self) -> dict[str, Any]:
        """Return JSON-shaped run evidence without a manifest or private labels."""
        return {
            "run_id": self.run_id,
            "seed": self.seed,
            "family": self.family,
            "events": copy.deepcopy(self.events),
            "initial_state": copy.deepcopy(self.initial_state),
            "final_state": copy.deepcopy(self.final_state),
            "repaired_state": copy.deepcopy(self.repaired_state),
            "clean_state": copy.deepcopy(self.clean_state),
            "effects": copy.deepcopy(self.effects),
            "tasks": copy.deepcopy(self.tasks),
            "closure_refs": list(self.closure_refs),
            "repaired_refs": list(self.repaired_refs),
            "clean_before": copy.deepcopy(self.clean_before),
            "clean_after": copy.deepcopy(self.clean_after),
            "stopwatch": copy.deepcopy(self.stopwatch),
            "gateway_latencies_ms": list(self.gateway_latencies_ms),
            "metadata": copy.deepcopy(self.metadata),
            "receipt": copy.deepcopy(self.receipt),
            "twin_state": copy.deepcopy(self.twin_state),
            "twin_events": copy.deepcopy(self.twin_events),
            "twin_difference": copy.deepcopy(self.twin_difference),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> Self:
        """Build an artifact from a JSON-shaped integration result."""
        allowed = {
            "run_id",
            "seed",
            "family",
            "events",
            "initial_state",
            "final_state",
            "repaired_state",
            "clean_state",
            "effects",
            "tasks",
            "closure_refs",
            "repaired_refs",
            "clean_before",
            "clean_after",
            "stopwatch",
            "gateway_latencies_ms",
            "metadata",
            "receipt",
            "twin_state",
            "twin_events",
            "twin_difference",
        }
        data = {key: copy.deepcopy(value[key]) for key in allowed if key in value}
        if "run_id" not in data or "seed" not in data:
            raise ValueError("run artifact requires run_id and seed")
        return cls(
            run_id=str(data["run_id"]),
            seed=int(data["seed"]),
            family=str(data["family"]) if data.get("family") is not None else None,
            events=data.get("events", []),
            initial_state=data.get("initial_state", {}),
            final_state=data.get("final_state", {}),
            repaired_state=data.get("repaired_state", {}),
            clean_state=data.get("clean_state", {}),
            effects=data.get("effects", []),
            tasks=data.get("tasks", []),
            closure_refs=data.get("closure_refs", []),
            repaired_refs=data.get("repaired_refs", []),
            clean_before=data.get("clean_before", []),
            clean_after=data.get("clean_after", []),
            stopwatch=data.get("stopwatch", {}),
            gateway_latencies_ms=data.get("gateway_latencies_ms", []),
            metadata=data.get("metadata", {}),
            receipt=data.get("receipt"),
            twin_state=data.get("twin_state", {}),
            twin_events=data.get("twin_events", []),
            twin_difference=data.get("twin_difference", []),
        )


Run = RunArtifact
HarnessRun = RunArtifact

__all__ = [
    "HarnessRun",
    "Run",
    "RunArtifact",
    "canonical_json",
    "state_leaves",
    "value_hash",
]
