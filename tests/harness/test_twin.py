"""W12 deterministic twin and check-8 acceptance tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.runs import RunArtifact
from harness.scripted import run_labelled_case
from harness.twin import twin
from rippleback.closure import closure
from rippleback.closure.memview import InMemoryLedgerView


def _run(family: str) -> object:
    return run_labelled_case(family, seed=2026, invoices=2, vendors=1, invoice_index=1)


def test_twin_replays_same_seed_without_fault_and_is_exact() -> None:
    labelled = _run("F05")
    result = labelled.run
    first = twin(result)
    second = twin(result)

    assert first.seed == result.seed
    assert first.final_state != result.final_state
    assert first.as_dict() == second.as_dict()
    assert first.manifest["comparison"] == "exact"


@pytest.mark.parametrize("family", ("F05", "F06", "F01", "F13"))
def test_twin_difference_matches_manifest_item_labels(family: str) -> None:
    labelled = _run(family)
    item_labels = {
        (item["kind"], item["name"])
        for item in labelled.reveal_manifest().ground_truth["intended_tainted"]
        if item["kind"] in {"record", "effect"}
    }
    difference = {
        (item["kind"], item["name"])
        for item in labelled.run.twin_difference
        if item["kind"] in {"record", "effect"}
    }

    expected = {
        "F05": {("record", "vendor_bank_account:VBA00001")},
        "F06": {("effect", "bank.payout#invoice_1")},
        "F01": {("record", "invoice:INV000001")},
        "F13": set(),
    }[family]
    assert difference == expected
    assert difference <= item_labels


def test_twin_has_bundle_check8_shape() -> None:
    labelled = _run("F05")
    twin_run = twin(labelled.run)

    assert twin_run.manifest["twin_state_path"] == "twin/twin_state.jsonl"
    assert twin_run.twin_state
    assert all(
        set(leaf) == {"record_key", "version_id", "value_hash"} for leaf in twin_run.twin_state
    )
    assert set(twin_run.compare_fields) == set(twin_run.final_state)
    assert twin_run.self_disagreement == []
    assert json.loads(json.dumps(twin_run.as_dict()))["twin_state"] == twin_run.twin_state


def test_twin_difference_is_contained_by_closure_when_w06_is_available() -> None:
    fixture_path = (
        Path(__file__).resolve().parents[2]
        / "contracts"
        / "fixtures"
        / "closure"
        / "closure_examples.json"
    )
    examples = json.loads(fixture_path.read_text(encoding="utf-8"))["examples"]
    example = next(item for item in examples if item["id"] == "X1_chain")
    bodies = json.loads(json.dumps(example["log"]).replace("VBA1", "VBA00001"))
    view = InMemoryLedgerView.from_bodies(bodies)
    damage = closure(example["roots"], view)

    labelled = _run("F05")
    record_difference = next(
        item for item in labelled.run.twin_difference if item["kind"] == "record"
    )
    closed_record_keys = {
        metadata.record_key
        for member in damage
        if (metadata := view.version(member.ref)) is not None
    }
    assert record_difference["name"] in closed_record_keys


def test_twin_accepts_run_artifact_round_trip() -> None:
    labelled = _run("F06")
    restored = RunArtifact.from_mapping(labelled.run.as_dict())
    assert twin(restored).as_dict() == twin(labelled.run).as_dict()
