"""Contract tests: the schemas are valid and every fixture validates against its schema.

These run on every `make check`. A contract and its example cannot drift apart silently, which is
what lets seven work items build against contracts/ without talking to each other.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

REPO = Path(__file__).resolve().parents[1]
CONTRACTS = REPO / "contracts"
FIXTURES = CONTRACTS / "fixtures"

SCHEMA_FILES = sorted(CONTRACTS.glob("*.schema.json"))

# fixture path -> (schema file, whether the fixture is a list of instances)
FIXTURE_CASES: list[tuple[str, str, bool]] = [
    ("closure/closure_examples.json", "closure_example.schema.json", False),
    ("events/incident_inc_0007.json", "events.schema.json", True),
    ("receipt/receipt_inc_0007.json", "receipt.schema.json", False),
    ("manifest/manifest_f05.json", "manifest.schema.json", False),
]


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def registry() -> Registry[Any]:
    resources = []
    for path in SCHEMA_FILES:
        schema = load(path)
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return Registry().with_resources(resources)


def test_schema_files_exist() -> None:
    names = {path.name for path in SCHEMA_FILES}
    assert names == {
        "closure_example.schema.json",
        "events.schema.json",
        "manifest.schema.json",
        "receipt.schema.json",
    }


@pytest.mark.parametrize("path", SCHEMA_FILES, ids=lambda p: p.name)
def test_schema_is_valid(path: Path) -> None:
    schema = load(path)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].startswith("https://rippleback.dev/contracts/")
    Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize(("fixture", "schema_name", "is_list"), FIXTURE_CASES, ids=lambda v: str(v))
def test_fixture_validates(fixture: str, schema_name: str, is_list: bool) -> None:
    schema = load(CONTRACTS / schema_name)
    validator = Draft202012Validator(schema, registry=registry())
    instance = load(FIXTURES / fixture)
    instances = instance if is_list else [instance]
    for item in instances:
        errors = sorted(validator.iter_errors(item), key=lambda e: list(e.absolute_path))
        assert not errors, f"{fixture}: " + "; ".join(
            f"{list(e.absolute_path)}: {e.message}" for e in errors[:5]
        )


def test_closure_examples_cover_the_spec() -> None:
    """The worked examples named in closure_spec.md section 7 are all present and well formed."""
    data = load(FIXTURES / "closure" / "closure_examples.json")
    ids = [example["id"] for example in data["examples"]]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 5
    spec = (CONTRACTS / "closure_spec.md").read_text(encoding="utf-8")
    for example_id in ids:
        assert example_id in spec, f"{example_id} is not described in closure_spec.md"
    for example in data["examples"]:
        closure_refs = {member["ref"] for member in example["expected_closure"]}
        excluded = set(example["expected_excluded"])
        assert not closure_refs & excluded, f"{example['id']}: ref both included and excluded"
        assert set(example["roots"]) <= closure_refs, f"{example['id']}: a root is not in R1"
        roots = {m["ref"] for m in example["expected_closure"] if m["rule"] == "R1"}
        assert roots == set(example["roots"]), f"{example['id']}: R1 members are not the roots"


def test_closure_example_version_roots_are_resolvable() -> None:
    """closure_spec.md section 2: a version root is written in the view or listed in its table."""
    data = load(FIXTURES / "closure" / "closure_examples.json")
    for example in data["examples"]:
        written = {e["payload"]["version"] for e in example["log"] if e["kind"] == "write"}
        listed = {v["version_id"] for v in example.get("versions", [])}
        assert not written & listed, f"{example['id']}: a listed version is also written"
        for root in example["roots"]:
            if root.startswith("version:"):
                assert root in written | listed, f"{example['id']}: {root} is unresolvable"
        first_seq = min(e["seq"] for e in example["log"])
        for meta in example.get("versions", []):
            seq = meta["writer_event_seq"]
            assert seq is None or seq < first_seq, f"{example['id']}: listed version is in view"


def test_receipt_counts_agree_with_arrays() -> None:
    """Check 5 of contracts/bundle.md, applied to the receipt fixture."""
    receipt = load(FIXTURES / "receipt" / "receipt_inc_0007.json")
    counts = receipt["counts"]
    restored = receipt["restored_versions"]
    assert counts["damage_set"] == len(receipt["damage_set"]["members"])
    assert counts["restored"] == sum(1 for r in restored if r["mode"] in ("restore", "tombstone"))
    assert counts["rederived"] == sum(1 for r in restored if r["mode"] == "rederive")
    assert counts["effects_cancelled"] == sum(
        1 for e in receipt["effects"] if e["action"] == "cancelled"
    )
    assert counts["effects_compensated"] == sum(
        1 for e in receipt["effects"] if e["action"] == "compensated"
    )
    assert counts["tasks_redone"] == sum(
        1 for t in receipt["tasks"] if t["disposition"] == "redone"
    )
    assert counts["tasks_cancelled"] == sum(
        1 for t in receipt["tasks"] if t["disposition"] == "cancelled"
    )
    assert counts["open_items"] == len(receipt["open_items"])
    assert counts["clean_versions_untouched"] == receipt["clean_set_merkle"]["leaf_count"]
