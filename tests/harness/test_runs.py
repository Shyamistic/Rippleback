"""W11 run artifact tests."""

from __future__ import annotations

from harness.runs import RunArtifact, state_leaves, value_hash


def test_state_leaves_are_stable_and_sorted() -> None:
    state = {
        "invoice": {
            "invoice:INV2": {"amount_minor": 2},
            "invoice:INV1": {"amount_minor": 1},
        }
    }

    leaves = state_leaves(state)

    assert [leaf["record_key"] for leaf in leaves] == ["invoice:INV1", "invoice:INV2"]
    assert leaves[0]["value_hash"] == value_hash({"amount_minor": 1})
    assert leaves[0]["version_id"].startswith("version:synthetic:")


def test_run_artifact_round_trips_without_labels() -> None:
    artifact = RunArtifact(
        run_id="run_1",
        seed=1,
        family="F05",
        metadata={"note": "public"},
    )

    restored = RunArtifact.from_mapping(artifact.as_dict())

    assert restored.run_id == artifact.run_id
    assert restored.family == "F05"
    assert "ground_truth" not in restored.as_dict()
    assert restored.clone() is not restored
