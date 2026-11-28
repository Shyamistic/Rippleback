"""The ten frozen closure examples are the verifier's closure vectors."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rb_verify.closure import closure

ROOT = Path(__file__).parents[2]


def test_all_closure_examples_match_contract_vectors() -> None:
    fixture: Any = json.loads(
        (ROOT / "contracts" / "fixtures" / "closure" / "closure_examples.json").read_text(
            encoding="utf-8"
        )
    )
    for example in fixture["examples"]:
        result = closure(example["roots"], example["log"], example.get("versions", []))
        expected = {
            member["ref"]: (
                member["rule"],
                member.get("via"),
                member.get("refinement"),
                member.get("fault_only", False),
            )
            for member in example["expected_closure"]
        }
        actual = {
            ref: (
                member.rule,
                None
                if member.via_from is None
                else {"from": member.via_from, "event_seq": member.via_seq},
                member.refinement,
                member.fault_only,
            )
            for ref, member in result.members.items()
        }
        assert actual == expected, example["id"]
        assert not set(example["expected_excluded"]) & set(actual), example["id"]
