"""W17 acceptance tests for the complete development library and private loader."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from harness.faults import FaultScenario, FaultSpec, inject, load_heldout_families
from harness.generators.g1 import generate
from harness.manifest import validate_manifest
from harness.scripted import build_manifest

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("family", [f"F{number:02d}" for number in range(1, 17)])
@pytest.mark.parametrize("seed", (11, 23, 37, 41, 59))
def test_each_development_family_injects_and_validates(family: str, seed: int) -> None:
    spec = FaultSpec.for_family(family, seed=seed, invoice_index=1)
    scenario = FaultScenario(generate(seed, invoices=2, vendors=2, shared_reference_fanout=2))
    inject(spec, scenario)
    manifest = build_manifest(scenario.workload, spec).reveal()
    validate_manifest(manifest.as_dict(reveal_ground_truth=True))
    schema = json.loads((REPO / "contracts" / "manifest.schema.json").read_text(encoding="utf-8"))
    assert not list(
        Draft202012Validator(schema).iter_errors(manifest.as_dict(reveal_ground_truth=True))
    )
    assert scenario.metadata is not None
    assert scenario.metadata["documented_surface"] == spec.surfaces[0]
    assert scenario.metadata["ground_truth_writes"]
    assert manifest["author"] == "W17, GPT-5.6 Luna coding agent"


def test_external_loader_refuses_repository_path() -> None:
    with pytest.raises(ValueError, match="outside the repository"):
        load_heldout_families(REPO)


def test_external_loader_loads_a_family_from_outside_repository(tmp_path: Path) -> None:
    module = tmp_path / "sample.py"
    module.write_text(
        "FAMILY = {'name': 'private_sample', 'surfaces': ['outside_party_message']}\n"
        "def inject(spec, scenario): return scenario\n",
        encoding="utf-8",
    )
    loaded = load_heldout_families(tmp_path)
    assert list(loaded) == ["private_sample"]
    assert loaded["private_sample"].inject is not None
