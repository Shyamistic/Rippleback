"""The worked examples of closure_spec.md section 7 (revision 2.2: X1 to X21), loaded from the
fixture file.

Each example must give exactly its expected members (reference, rule, edge, refinement and
fault_only), and none of its expected exclusions. The cases are not copied here: they are read
from contracts/fixtures/closure/closure_examples.json, which W10 loads as well. An example's log
is already a view, so every event in it is read whatever its epoch; its optional `versions` list
is the version table.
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
    TaskOutput,
    UnresolvedRootError,
    closure,
    damage_set_hash,
)

from .schema import CONTRACTS, FIXTURES, closure_examples, load_json

EXAMPLES = closure_examples()
BY_ID = {example["id"]: example for example in EXAMPLES}


def normalised(member: dict[str, Any]) -> dict[str, Any]:
    out = dict(member)
    out.setdefault("fault_only", False)
    return out


def view_of(example: dict[str, Any], **kwargs: Any) -> InMemoryLedgerView:
    return InMemoryLedgerView.from_bodies(
        example["log"], versions=example.get("versions", ()), **kwargs
    )


def computed(example: dict[str, Any]) -> DamageSet:
    return closure(example["roots"], view_of(example))


def test_the_fixture_has_the_twenty_one_revision_2_2_vectors() -> None:
    ids = [example["id"] for example in EXAMPLES]
    assert ids == [
        f"X{n}_" + example["id"].split("_", 1)[1] for n, example in enumerate(EXAMPLES, 1)
    ]
    assert len(ids) == 21
    for negative in ("X6_predicate_immutable_field", "X7_queue_claim_refinement"):
        assert BY_ID[negative]["expected_excluded"]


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
    """Check 3 of bundle.md on the fixture incident: the view is the events of epochs below the
    repair's epoch, and it gives the same members, the same edges and the same hash."""
    events = load_json(FIXTURES / "events" / "incident_inc_0007.json")
    receipt = load_json(FIXTURES / "receipt" / "receipt_inc_0007.json")
    roots = [root["ref"] for root in receipt["roots"]]
    repair_epoch = receipt.get("repair_epoch", 1)
    view = InMemoryLedgerView.from_bodies(events, below_epoch=repair_epoch)
    assert all(event.epoch < repair_epoch for event in view.events_in_seq_order())
    damage = closure(roots, view)
    assert [m.to_json() for m in damage.members] == receipt["damage_set"]["members"]
    assert damage.damage_set_hash == receipt["damage_set"]["damage_set_hash"]
    # The repair's own events add nothing: a restore copies a clean source and a redo write is
    # exempt from the base-version edge (rule R3(c)), so the full log gives the same set.
    assert closure(roots, InMemoryLedgerView.from_bodies(events)).refs == damage.refs


def test_unresolvable_version_root_is_an_error() -> None:
    """X17 without its version table: the root's table is unknown, so R4(b) cannot be
    evaluated, and the closure must refuse rather than guess (`E_ROOT_UNRESOLVED`)."""
    example = BY_ID["X17_preexisting_version_root"]
    with pytest.raises(UnresolvedRootError):
        closure(example["roots"], InMemoryLedgerView.from_bodies(example["log"]))


def test_a_later_repair_view_drops_the_repair_epoch_events() -> None:
    """X18 read as the view of a repair in epoch 1: the epoch-1 restore of the root's record is
    not in the view, so its product is not in the set; everything else is unchanged."""
    example = BY_ID["X18_repair_history"]
    full = computed(example)
    earlier = closure(example["roots"], view_of(example, below_epoch=1))
    assert "version:v_b2" in full.refs
    assert earlier.refs == full.refs - {"version:v_b2"}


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
    """Returns its lookups in reverse order, to show the result does not depend on it."""

    def direct_inputs(self, ref: str) -> Sequence[TaskInput]:
        return tuple(reversed(super().direct_inputs(ref)))

    def writes_based_on(self, ref: str) -> Sequence[TaskOutput]:
        return tuple(reversed(super().writes_based_on(ref)))


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_result_does_not_depend_on_root_or_worklist_order(example: dict[str, Any]) -> None:
    view = ShuffledView.from_bodies(example["log"], versions=example.get("versions", ()))
    roots = list(reversed(example["roots"])) + list(example["roots"])
    assert closure(roots, view) == computed(example)


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_inputs_touching_agrees_with_the_staged_lookups(example: dict[str, Any]) -> None:
    """The strategy.md `inputs_touching` form names the inputs a member can taint: its direct
    readers and, for a version, its R4(b) readers. The closure drops an R4(b) reader that a
    tombstone of the member's key supersedes (revision 2.2), because whether that tombstone is
    clean depends on C, which the view does not know; every other listed input is tainted."""
    view = view_of(example)
    damage = computed(example)
    tainted_tasks = {m.ref for m in damage.members if m.ref.startswith("task:")}
    log = example["log"]
    for member in damage.members:
        for inp in view.inputs_touching(member.ref):
            if "task:" + inp.task_id in tainted_tasks:
                continue
            meta, site = view.version(member.ref), view.version_site(member.ref)
            assert meta is not None and site is not None, (member.ref, inp)
            assert inp.kind == "predicate_read"
            assert any(
                e["kind"] == "write"
                and e["payload"]["op"] == "delete"
                and e["payload"]["record_key"] == meta.record_key
                and site.write_seq <= e["seq"] < inp.seq
                for e in log
            ), (member.ref, inp)


def test_invalid_root_is_rejected() -> None:
    view = InMemoryLedgerView.from_bodies(EXAMPLES[0]["log"])
    with pytest.raises(InvalidRefError):
        closure(["v_bank1"], view)


def test_empty_roots_give_an_empty_set() -> None:
    damage = closure([], InMemoryLedgerView.from_bodies(EXAMPLES[0]["log"]))
    assert len(damage) == 0
    assert damage.to_json()["members"] == []
