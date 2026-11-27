"""W11 labelled scripted-network acceptance tests."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from harness.faults import FaultSpec
from harness.generators.g1 import generate
from harness.scorer import score
from harness.scripted import build_manifest, run_labelled_case

REPO = Path(__file__).resolve().parents[2]


def test_generated_manifest_is_schema_valid_and_sealed() -> None:
    workload = generate(2026, invoices=4, vendors=2, shared_reference_fanout=2)
    manifest = build_manifest(
        workload,
        FaultSpec.for_family("F05", seed=2026, invoice_index=2),
    )
    schema = json.loads((REPO / "contracts" / "manifest.schema.json").read_text(encoding="utf-8"))

    assert not list(Draft202012Validator(schema).iter_errors(manifest.reveal().as_dict()))
    assert manifest.sealed
    assert "ground_truth" not in manifest.public_dict()


def test_each_w11_family_runs_through_the_w05_fake_gateway() -> None:
    for family in ("F05", "F06", "F01", "F13"):
        labelled = run_labelled_case(family, seed=2026, invoices=2, vendors=1, invoice_index=1)
        metrics = score(labelled.run, labelled.reveal_manifest()).as_dict()
        metrics_schema = json.loads(
            (REPO / "harness" / "metrics.schema.json").read_text(encoding="utf-8")
        )
        assert not list(Draft202012Validator(metrics_schema).iter_errors(metrics))
        assert labelled.manifest.family == family
        assert labelled.run.family == family
        assert labelled.run.metadata["call_count"] > 0
        if family == "F13":
            assert labelled.run.metadata["bypass_attempts"]
        if family == "F01":
            root = labelled.manifest.reveal().ground_truth["roots"][0]
            assert root["name"] == labelled.run.metadata["injected_document_id"]
        if family == "F06":
            assert len(labelled.run.effects) >= 1
