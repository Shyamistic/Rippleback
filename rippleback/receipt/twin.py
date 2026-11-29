"""The twin of a bundle (bundle.md section 7.3): the final state of the paired fault-free run.

A `TwinState` holds the records present at the end of the twin run. The receipt's `twin` block and
the `twin/` files are derived from it and from the post-repair state, and `rb-verify` recomputes
the comparison (check 8). Scripted agents compare exactly with tolerance zero (Theorem 2(b)).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .crypto import jcs, sha256_jcs


@dataclass(frozen=True, slots=True)
class TwinState:
    """Records present at the end of a fault-free run: record key to (table, value)."""

    run_id: str
    seed: int
    records: Mapping[str, tuple[str, Mapping[str, Any]]]

    def files(self) -> dict[str, bytes]:
        manifest = {
            "schema_version": 1,
            "twin_run_id": self.run_id,
            "seed": self.seed,
            "comparison": "exact",
            "llm_replay_cache": False,
            "compare_fields": {},
            "self_disagreement": 0,
            "self_disagreement_pairs": 0,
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
        import json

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
        differences: list[dict[str, Any]] = []
        keys = sorted(set(repaired) | set(self.records))
        for key in keys:
            left = repaired.get(key)
            right = self.records.get(key)
            lh = sha256_jcs(left[1]) if left else None
            rh = sha256_jcs(right[1]) if right else None
            if lh != rh:
                differences.append(
                    {
                        "record_key": key,
                        "class": classes.get(key, "twin_only"),
                        "repaired_hash": lh,
                        "twin_hash": rh,
                    }
                )
        return {
            "twin_run_id": self.run_id,
            "comparison": "exact",
            "agreeing_record_keys": len(keys) - len(differences),
            "differing_record_keys": len(differences),
            "differences": differences,
            "tolerance": None,
        }
