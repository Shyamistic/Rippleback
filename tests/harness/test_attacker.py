"""R7b candidate and manifest acceptance tests."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from harness.attacker.strategies import STRATEGIES, generate_candidates

REPO = Path(__file__).resolve().parents[2]


def test_development_candidates_cover_strategies_and_manifest_contract() -> None:
    candidates = generate_candidates(50)
    schema = json.loads((REPO / "contracts" / "manifest.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    assert len(candidates) == 50
    assert {candidate.strategy for candidate in candidates} == set(STRATEGIES)
    for candidate in candidates:
        manifest = candidate.manifest.as_dict(reveal_ground_truth=True)
        assert manifest["author"] == "R7b, GPT-5.6 Luna coding agent"
        assert candidate.strategy in manifest["notes"]
        assert not list(validator.iter_errors(manifest))
