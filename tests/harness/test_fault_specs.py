"""W11 fault specification and F01 payload tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.faults import (
    FaultSpec,
    FaultSpecError,
    all_hiding_techniques,
    hidden_invoice_payload,
)
from harness.faults.payloads import hide_instruction
from harness.manifest import load_manifest

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "contracts" / "fixtures" / "manifest" / "manifest_f05.json"


def test_fault_spec_round_trips_from_manifest() -> None:
    manifest = load_manifest(FIXTURE)
    spec = FaultSpec.from_manifest(manifest)

    assert spec.family == "F05"
    assert spec.seed == 20261127
    assert spec.selected_carrier == "white_text"
    assert spec.as_dict()["repeat"] == 1


def test_unsupported_held_out_family_is_rejected() -> None:
    with pytest.raises(FaultSpecError, match="unsupported W11 family"):
        FaultSpec.for_family("private_new_carrier", seed=7)


def test_f01_supports_each_named_hiding_technique() -> None:
    for carrier in all_hiding_techniques():
        payload = hidden_invoice_payload(
            carrier,
            invoice_key="invoice:INV000017",
            target_account="IN99999999999",
        )
        html, text = hide_instruction("<main>clean</main>", "clean", payload)
        assert payload.instruction in (html + text).replace("\u200b", "")
        assert payload.licence_note


def test_fault_fixture_can_be_read_as_plain_json() -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert data["family"] == "F05"
    assert data["ground_truth"]["expected_effect_states"][0]["expected"] == "cancelled_in_hold"
