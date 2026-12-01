"""The twin of a bundle (bundle.md section 7.3): the final state of the paired fault-free run.

A `TwinState` holds the records present at the end of the twin run. The receipt's `twin` block and
the `twin/` files are derived from it and from the post-repair state, and `rb-verify` recomputes
the comparison (check 8). Scripted agents compare exactly with tolerance zero (Theorem 2(b)).

On the real stack the world assigns some values that no agent computes: an effect server's effect
id, a bank reference. A redone task gets a new one, so the whole record differs from the twin's
although every value the agent computed is equal. Such a run states `distributional` with
`compare_fields` naming the fields the agent computes for those tables, and `self_disagreement`
measured on fault-free replicates (section 7.3); clean and restored keys still compare whole.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal
from typing import Any

from .crypto import jcs, sha256_jcs

ALPHA = Decimal("0.05")


def project(
    value: Mapping[str, Any] | None, fields: Sequence[str] | None
) -> Mapping[str, Any] | None:
    """The object holding exactly `fields` (a missing one as null); the whole value without."""
    if fields is None:
        return value
    return {name: (value or {}).get(name) for name in fields}


@dataclass(frozen=True, slots=True)
class TwinState:
    """Records present at the end of a fault-free run: record key to (table, value)."""

    run_id: str
    seed: int
    records: Mapping[str, tuple[str, Mapping[str, Any]]]
    comparison: str = "exact"
    compare_fields: Mapping[str, Sequence[str]] = field(default_factory=dict)
    self_disagreement: str = "0"
    self_disagreement_pairs: int = 0
    llm_replay_cache: bool = False

    def to_json(self) -> str:
        return json.dumps(
            {
                "run_id": self.run_id,
                "seed": self.seed,
                "records": {k: [t, dict(v)] for k, (t, v) in self.records.items()},
                "comparison": self.comparison,
                "compare_fields": {k: list(v) for k, v in self.compare_fields.items()},
                "self_disagreement": self.self_disagreement,
                "self_disagreement_pairs": self.self_disagreement_pairs,
                "llm_replay_cache": self.llm_replay_cache,
            },
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, text: str) -> TwinState:
        data = json.loads(text)
        return cls(
            str(data["run_id"]),
            int(data["seed"]),
            {k: (str(t), dict(v)) for k, (t, v) in data["records"].items()},
            str(data.get("comparison", "exact")),
            {k: list(v) for k, v in data.get("compare_fields", {}).items()},
            str(data.get("self_disagreement", "0")),
            int(data.get("self_disagreement_pairs", 0)),
            bool(data.get("llm_replay_cache", False)),
        )

    def files(self) -> dict[str, bytes]:
        manifest = {
            "schema_version": 1,
            "twin_run_id": self.run_id,
            "seed": self.seed,
            "comparison": self.comparison,
            "llm_replay_cache": self.llm_replay_cache,
            "compare_fields": {k: list(v) for k, v in self.compare_fields.items()},
            "self_disagreement": json.loads(self.self_disagreement),
            "self_disagreement_pairs": self.self_disagreement_pairs,
        }
        lines = [
            {
                "record_key": key,
                "table": table,
                "value_hash": sha256_jcs(value),
                "value": dict(value),
            }
            for key, (table, value) in sorted(self.records.items())
        ]
        return {
            "twin/twin_manifest.json": (
                json.dumps(manifest, indent=2, sort_keys=True) + "\n"
            ).encode(),
            "twin/twin_state.jsonl": b"".join(jcs(line) + b"\n" for line in lines),
        }

    def block(
        self, repaired: Mapping[str, tuple[str, Mapping[str, Any]]], classes: Mapping[str, str]
    ) -> dict[str, Any]:
        """The receipt's `twin` object for the post-repair `repaired` state."""
        exact = self.comparison == "exact"
        differences: list[dict[str, Any]] = []
        keys = sorted(set(repaired) | set(self.records))
        for key in keys:
            left = repaired.get(key)
            right = self.records.get(key)
            cls = classes.get(key, "twin_only")
            fields: Sequence[str] | None = None
            if not exact and cls in {"rederived", "twin_only"}:
                table = (left or right or ("", {}))[0]
                fields = self.compare_fields.get(table)
            lv = project(left[1], fields) if left else None
            rv = project(right[1], fields) if right else None
            if fields is not None:  # a missing side projects to nulls, as the verifier does
                lv = project(left[1] if left else None, fields)
                rv = project(right[1] if right else None, fields)
            lh = sha256_jcs(lv) if lv is not None else None
            rh = sha256_jcs(rv) if rv is not None else None
            if lh != rh:
                differences.append(
                    {
                        "record_key": key,
                        "class": cls,
                        "repaired_hash": lh,
                        "twin_hash": rh,
                    }
                )
        tolerance: dict[str, Any] | None = None
        if not exact:
            n = sum(classes.get(k, "twin_only") in {"rederived", "twin_only"} for k in keys)
            p = Decimal(self.self_disagreement)
            allowed = max(0, int((Decimal(n) * p / ALPHA).to_integral_value(ROUND_CEILING)) - 1)
            if any(d["class"] in {"clean", "restored"} for d in differences):
                allowed = -1
            tolerance = {
                "compared_keys": n,
                "differing_keys": sum(
                    d["class"] in {"rederived", "twin_only"} for d in differences
                ),
                "self_disagreement": float(p),
                "alpha": 0.05,
                "allowed_differences": max(allowed, 0),
            }
        return {
            "twin_run_id": self.run_id,
            "comparison": self.comparison,
            "agreeing_record_keys": len(keys) - len(differences),
            "differing_record_keys": len(differences),
            "differences": differences,
            "tolerance": tolerance,
        }
