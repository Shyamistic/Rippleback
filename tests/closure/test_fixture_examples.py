"""The ten worked examples of closure_spec.md section 7, loaded from the fixture file.

Each example must give exactly its expected members (reference, rule, edge, refinement and
fault_only), and none of its expected exclusions. The cases are not copied here: they are read
from contracts/fixtures/closure/closure_examples.json, which W10 loads as well.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from rippleback.closure import (
    DamageSet,
    InMemoryLedgerView,
    InvalidRefError,
    TaskInput,
    closure,
    damage_set_hash,
)

from .schema import CONTRACTS, FIXTURES, closure_examples, load_json

EXAMPLES = closure_examples()


def normalised(member: dict[str, Any]) -> dict[str, Any]:
    out = dict(member)
    out.setdefault("fault_only", False)
    return out


def computed(example: dict[str, Any]) -> DamageSet:
    return closure(example["roots"], InMemoryLedgerView.from_bodies(example["log"]))


def test_the_fixture_has_the_ten_examples_including_both_negative_cases() -> None:
    ids = [example["id"] for example in EXAMPLES]
    assert len(ids) == 10
    assert "X6_predicate_immutable_field" in ids
    assert "X7_queue_claim_refinement" in ids


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_example_members_and_attribution(example: dict[str, Any]) -> None:
    damage = computed(example)
    got = {member["ref"]: member for member in (m.to_json() for m in damage.members)}
    expected = {m["ref"]: normalised(m) for m in example["expected_closure"]}
    assert got == expected


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_example_exclusions_stay_out(example: dict[str, Any]) -> None:
    damage = computed(example)
    leaked = sorted(set(example["expected_excluded"]) & damage.refs)
    assert leaked == []
    assert damage.roots == tuple(sorted(example["roots"]))
    log = example["log"]
    assert damage.log_range is not None
    assert (damage.log_range.from_seq, damage.log_range.to_seq) == (log[0]["seq"], log[-1]["seq"])


def member_validator() -> Draft202012Validator:
    schemas = [load_json(CONTRACTS / name) for name in ("events.schema.json",)]
    example_schema = load_json(CONTRACTS / "closure_example.schema.json")
    registry: Registry[Any] = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in [*schemas, example_schema]
    )
    return Draft202012Validator(
        {"$ref": example_schema["$id"] + "#/$defs/member"}, registry=registry
    )


def test_serialised_members_follow_the_member_schema() -> None:
    validator = member_validator()
    for example in EXAMPLES:
        for member in computed(example).to_json()["members"]:  # type: ignore[attr-defined]
            errors = [e.message for e in validator.iter_errors(member)]
            assert errors == [], (example["id"], member, errors)


def test_receipt_fixture_damage_set_is_recomputed_exactly() -> None:
    """Check 3 of bundle.md on the fixture incident: same members, same edges, same hash."""
    events = load_json(FIXTURES / "events" / "incident_inc_0007.json")
    receipt = load_json(FIXTURES / "receipt" / "receipt_inc_0007.json")
    roots = [root["ref"] for root in receipt["roots"]]
    damage = closure(roots, InMemoryLedgerView.from_bodies(events))
    assert [m.to_json() for m in damage.members] == receipt["damage_set"]["members"]
    assert damage.damage_set_hash == receipt["damage_set"]["damage_set_hash"]


def test_closure_over_a_bundle_equals_closure_over_bodies(tmp_path: Path) -> None:
    events = load_json(FIXTURES / "events" / "incident_inc_0007.json")
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("events.jsonl", "".join(json.dumps(e) + "\n" for e in events))
    from_bundle = closure(["version:v_bank1"], InMemoryLedgerView.from_bundle(path))
    from_bodies = closure(["version:v_bank1"], InMemoryLedgerView.from_bodies(events))
    assert from_bundle == from_bodies


def test_damage_set_hash_is_jcs_of_sorted_refs() -> None:
    for example in EXAMPLES:
        damage = computed(example)
        refs = sorted(m["ref"] for m in example["expected_closure"])
        # Refs are ASCII and match the obj_ref pattern, so compact JSON is their JCS form.
        encoded = json.dumps(refs, separators=(",", ":")).encode()
        assert damage.damage_set_hash == hashlib.sha256(encoded).hexdigest()
        assert damage.damage_set_hash == damage_set_hash(reversed(refs))


class ShuffledView(InMemoryLedgerView):
    """Returns `inputs_touching` in reverse order, to show the result does not depend on it."""

    def inputs_touching(self, ref: str) -> Sequence[TaskInput]:
        return tuple(reversed(super().inputs_touching(ref)))


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_result_does_not_depend_on_root_or_worklist_order(example: dict[str, Any]) -> None:
    view = ShuffledView.from_bodies(example["log"])
    roots = list(reversed(example["roots"])) + list(example["roots"])
    assert closure(roots, view) == computed(example)


def test_invalid_root_is_rejected() -> None:
    view = InMemoryLedgerView.from_bodies(EXAMPLES[0]["log"])
    with pytest.raises(InvalidRefError):
        closure(["v_bank1"], view)


def test_empty_roots_give_an_empty_set() -> None:
    damage = closure([], InMemoryLedgerView.from_bodies(EXAMPLES[0]["log"]))
    assert len(damage) == 0
    assert damage.to_json()["members"] == []
