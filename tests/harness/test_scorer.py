"""W11 scorer and metrics JSON tests."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from harness.faults import FaultSpec
from harness.generators.g1 import generate
from harness.manifest import load_manifest, manifest_from_dict
from harness.runs import RunArtifact
from harness.scorer import score
from harness.scripted import build_manifest

REPO = Path(__file__).resolve().parents[2]


def test_score_counts_repaired_and_clean_objects_from_labels() -> None:
    manifest_data = json.loads(
        (REPO / "contracts" / "fixtures" / "manifest" / "manifest_f05.json").read_text(
            encoding="utf-8"
        )
    )
    manifest = manifest_from_dict(manifest_data)
    run = {
        "run_id": "run-score",
        "repaired_refs": ["record:vendor_bank_account:VBA1", "effect:bank.payout#invoice_17"],
        "metadata": {
            "clean_comparison": {
                "invoice:INV7": True,
                "invoice:INV11": True,
                "vendor:V2": False,
            },
            "clean_task_count": 100,
        },
        "closure_refs": ["version:v_bank1", "task:t_pay1", "effect:e_pay1"],
    }

    metrics = score(run, manifest)

    assert metrics.repair_recall == 2 / 6
    assert metrics.healthy_retention == 2 / 3
    assert metrics.over_taint == 0.5
    encoded = json.loads(metrics.to_json())
    assert encoded["schema_version"] == 1
    assert encoded["repair_recall"] == metrics.repair_recall
    schema = json.loads((REPO / "harness" / "metrics.schema.json").read_text(encoding="utf-8"))
    assert not list(Draft202012Validator(schema).iter_errors(encoded))


def test_stopwatch_uses_receipt_contract_values() -> None:
    manifest = load_manifest(REPO / "contracts" / "fixtures" / "manifest" / "manifest_f05.json")
    run = {
        "run_id": "run-stopwatch",
        "receipt": {
            "stopwatch": {
                "identify_seconds": 22.0,
                "contain_seconds": 23.0,
            }
        },
    }

    metrics = score(run, manifest)

    assert metrics.time_to_identify == 22.0
    assert metrics.time_to_contain == 23.0


def test_scripted_family_produces_serialisable_metrics() -> None:
    workload = generate(4, invoices=2, vendors=1, shared_reference_fanout=2)
    manifest = build_manifest(workload, FaultSpec.for_family("F06", seed=4, invoice_index=1))
    run = RunArtifact(run_id="run-metrics", seed=4, family="F06")

    metrics = score(run, manifest.reveal())

    assert metrics.family == "F06"
    assert metrics.ground_truth_tainted == 3
    assert set(json.loads(metrics.to_json())) >= {
        "repair_recall",
        "healthy_retention",
        "time_to_identify",
        "time_to_contain",
    }
