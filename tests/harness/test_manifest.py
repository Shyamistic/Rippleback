"""W11 manifest loading and ground-truth sealing tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.manifest import ManifestSealedError, load_manifest, manifest_from_dict

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "contracts" / "fixtures" / "manifest" / "manifest_f05.json"


def test_fixture_loads_with_labels_visible_for_unsealed_manifest() -> None:
    manifest = load_manifest(FIXTURE)

    assert manifest.family == "F05"
    assert manifest.seed == 20261127
    assert manifest.labels_revealed
    assert manifest.ground_truth["roots"][0]["kind"] == "version"


def test_sealed_manifest_hides_ground_truth_until_revealed() -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["sealed"] = True
    manifest = manifest_from_dict(data)

    assert not manifest.labels_revealed
    assert "ground_truth" not in manifest.public_dict()
    with pytest.raises(ManifestSealedError):
        _ = manifest.ground_truth

    revealed = manifest.reveal()
    assert revealed.ground_truth["roots"]
    assert "ground_truth" in revealed.as_dict()


def test_manifest_rejects_multiple_onset_fields() -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["injection"]["onset"]["at_second"] = 1.0

    with pytest.raises(ValueError, match="exactly one onset"):
        manifest_from_dict(data)
