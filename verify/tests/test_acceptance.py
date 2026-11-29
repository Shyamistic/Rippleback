"""Acceptance coverage for honest and mutated signed bundles."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from rb_verify.canonical import jcs, sha256_bytes, sha256_jcs
from rb_verify.cli import main
from rb_verify.models import JsonObject, VerificationReport
from rb_verify.verifier import load_and_verify

from .bundle_builder import BuiltBundle, build_honest_bundle, mutate_bundle


def _code(report: VerificationReport, check_id: int) -> str | None:
    checks = report.checks
    check = next(item for item in checks if item.id == check_id)
    return check.code


@pytest.fixture
def honest(tmp_path: Path) -> BuiltBundle:
    return build_honest_bundle(tmp_path)


def test_honest_bundle_passes_and_twin_is_skipped(honest: BuiltBundle) -> None:
    report = load_and_verify(str(honest.path), honest.public_key)
    assert report.verdict == "pass"
    assert _code(report, 1) is None
    twin = next(check for check in report.checks if check.id == 8)
    assert twin.result == "skipped"
    assert twin.code is None


def test_honest_bundle_whose_redo_task_submits_an_effect_passes(tmp_path: Path) -> None:
    """The redo task_start names its task as `task:<id>`; its effect_submit event carries the bare
    id. Check 6 must still find the original task and accept the `rb-repair` key."""
    built = build_honest_bundle(tmp_path, redo_effect=True)
    report = load_and_verify(str(built.path), built.public_key)
    assert [(c.id, c.code) for c in report.checks if c.result == "fail"] == []
    assert report.verdict == "pass"


def test_cli_writes_contract_report(honest: BuiltBundle, tmp_path: Path) -> None:
    output = tmp_path / "report.json"
    assert main([str(honest.path), "--pubkey", honest.public_key, "--json", str(output)]) == 0
    report: JsonObject = json.loads(output.read_text(encoding="utf-8"))
    assert report["verdict"] == "pass"
    assert [check["id"] for check in report["checks"]] == list(range(1, 9))
    assert report["checks"][7]["result"] == "skipped"


def test_delete_event_fails_with_sequence_gap(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], _: dict[str, object]) -> None:
        lines = files["events.jsonl"].splitlines()
        del lines[1]
        files["events.jsonl"] = b"\n".join(lines) + b"\n"

    report = _verify_mutation(honest, tmp_path / "delete.zip", mutate)
    assert _code(report, 1) == "E_SEQ_GAP"


def test_edit_state_value_fails_merkle_check(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], _: dict[str, object]) -> None:
        lines = [json.loads(line) for line in files["state/versions.jsonl"].splitlines()]
        clean = next(line for line in lines if line["version_id"] == "version:v_inv7")
        clean["value"]["status"] = "edited"
        files["state/versions.jsonl"] = _jsonl(lines)

    report = _verify_mutation(honest, tmp_path / "state.zip", mutate)
    assert _code(report, 4) == "E_MERKLE_MISMATCH"


def test_reorder_events_fails_chain(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], _: dict[str, object]) -> None:
        lines = files["events.jsonl"].splitlines()
        lines[1], lines[2] = lines[2], lines[1]
        files["events.jsonl"] = b"\n".join(lines) + b"\n"

    report = _verify_mutation(honest, tmp_path / "reorder.zip", mutate)
    assert _code(report, 1) == "E_CHAIN_BROKEN"


def test_overclaim_repaired_record_fails_accounting(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(_: dict[str, bytes], receipt: dict[str, object]) -> None:
        restored = receipt["restored_versions"]
        assert isinstance(restored, list)
        restored.append(dict(restored[0], tainted_version="version:v_never_restored"))

    report = _verify_mutation(honest, tmp_path / "overclaim.zip", mutate, resign=True)
    assert _code(report, 5) == "E_MEMBER_DOUBLE_CLAIMED"


def test_omit_open_item_fails_accounting(tmp_path: Path) -> None:
    source = build_honest_bundle(tmp_path, open_item=True)

    def mutate(_: dict[str, bytes], receipt: dict[str, object]) -> None:
        receipt["open_items"] = []
        receipt["counts"]["open_items"] = 0  # type: ignore[index]

    report = _verify_mutation(source, tmp_path / "omit-open.zip", mutate, resign=True)
    assert _code(report, 5) == "E_MEMBER_UNACCOUNTED"


def test_clean_record_change_fails_clean_set_check(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], _: dict[str, object]) -> None:
        lines = [json.loads(line) for line in files["state/clean_after.jsonl"].splitlines()]
        lines[0]["value_hash"] = "0" * 64
        files["state/clean_after.jsonl"] = _jsonl(lines)

    report = _verify_mutation(honest, tmp_path / "clean-change.zip", mutate)
    assert _code(report, 4) == "E_CLEAN_SET_CHANGED"


def test_shrink_damage_set_fails_closure(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(_: dict[str, bytes], receipt: dict[str, object]) -> None:
        members = receipt["damage_set"]["members"]  # type: ignore[index]
        assert isinstance(members, list)
        members.pop()

    report = _verify_mutation(honest, tmp_path / "shrink.zip", mutate, resign=True)
    assert _code(report, 3) == "E_DAMAGE_SET_MISMATCH"
    check = next(item for item in report.checks if item.id == 3)
    assert check.extra.get("missing")


def test_forged_signature_fails_signature_check(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(_: dict[str, bytes], receipt: dict[str, object]) -> None:
        receipt["signature"]["value"] = base64.b64encode(b"x" * 64).decode("ascii")  # type: ignore[index]

    report = _verify_mutation(honest, tmp_path / "forged.zip", mutate)
    assert _code(report, 2) == "E_SIGNATURE_INVALID"


def test_truncated_chain_fails_witness_check(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], _: dict[str, object]) -> None:
        lines = files["events.jsonl"].splitlines()
        files["events.jsonl"] = b"\n".join(lines[:-1]) + b"\n"

    report = _verify_mutation(honest, tmp_path / "truncated.zip", mutate)
    assert _code(report, 1) == "E_WITNESS_MISMATCH"


def test_bank_statement_disagreement_fails_bank_check(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], _: dict[str, object]) -> None:
        files["bank/statement.json"] = _json(
            {
                "schema_version": 1,
                "entries": [{"kind": "payout", "idempotency_key": "not-submitted"}],
            }
        )

    report = _verify_mutation(honest, tmp_path / "bank.zip", mutate)
    assert _code(report, 6) == "E_BANK_EXTRA_ENTRY"


def test_honest_bundle_passes_pinned_witness(honest: BuiltBundle) -> None:
    report = load_and_verify(
        str(honest.path), honest.public_key, witness_pubkey=honest.witness_public_key
    )
    assert report.verdict == "pass"
    assert _code(report, 1) is None


def test_twin_compares_clean_and_repaired_state(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], receipt: dict[str, object]) -> None:
        versions = [json.loads(line) for line in files["state/versions.jsonl"].splitlines()]
        live = [
            line
            for line in versions
            if line.get("status") in {"live", "rederived"} and line.get("value") is not None
        ]
        files["twin/twin_manifest.json"] = _json({"comparison": "exact"})
        files["twin/twin_state.jsonl"] = _jsonl(live)
        receipt["twin"] = {"differing_record_keys": 0, "comparison": "exact", "differing": []}

    report = _verify_mutation(
        honest, tmp_path / "full-twin.zip", mutate, resign=True, run_twin=True
    )
    twin = next(item for item in report.checks if item.id == 8)
    assert twin.result == "pass"
    assert twin.code is None


def test_twin_omits_tombstoned_keys(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], receipt: dict[str, object]) -> None:
        versions = [json.loads(line) for line in files["state/versions.jsonl"].splitlines()]
        versions.append(
            dict(
                versions[0],
                record_key="invoice:DELETED",
                version_id="version:v_deleted",
                seq_no=99,
                value=None,
                value_hash=sha256_jcs(None),
                status="live",
            )
        )
        files["state/versions.jsonl"] = _jsonl(versions)
        files["twin/twin_manifest.json"] = _json({"comparison": "exact"})
        files["twin/twin_state.jsonl"] = _jsonl(
            [
                line
                for line in versions
                if line.get("value") is not None and line.get("status") in {"live", "rederived"}
            ]
        )
        receipt["twin"] = {"differing_record_keys": 0, "comparison": "exact", "differing": []}

    report = _verify_mutation(
        honest, tmp_path / "tombstone-twin.zip", mutate, resign=True, run_twin=True
    )
    twin = next(item for item in report.checks if item.id == 8)
    assert twin.result == "pass"
    assert twin.code is None


def test_wrong_compensation_key_fails_bank_check(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], receipt: dict[str, object]) -> None:
        effects = receipt["effects"]
        assert isinstance(effects, list)
        effect = dict(effects[0])
        effect["compensating_external_ref"] = "bank:comp-1"
        effects[0] = effect
        files["bank/statement.json"] = _json(
            {
                "schema_version": 1,
                "entries": [
                    {
                        "kind": "refund",
                        "bank_ref": "bank:comp-1",
                        "refund_of": None,
                        "idempotency_key": "wrong",
                    }
                ],
            }
        )

    report = _verify_mutation(honest, tmp_path / "bad-compensation.zip", mutate, resign=True)
    assert _code(report, 6) == "E_IDEMPOTENCY_KEY"


def test_missing_witness_gateway_id_fails_chain(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], receipt: dict[str, object]) -> None:
        checkpoints = [json.loads(line) for line in files["witness/checkpoints.jsonl"].splitlines()]
        for checkpoint in checkpoints:
            checkpoint.pop("gateway_id", None)
        files["witness/checkpoints.jsonl"] = _jsonl(checkpoints)
        receipt["witness_checkpoints"] = checkpoints

    report = _verify_mutation(honest, tmp_path / "missing-gateway.zip", mutate, resign=True)
    assert _code(report, 1) == "E_WITNESS_MISMATCH"


def test_pinned_witness_key_mismatch_fails(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], receipt: dict[str, object]) -> None:
        checkpoints = [json.loads(line) for line in files["witness/checkpoints.jsonl"].splitlines()]
        for checkpoint in checkpoints:
            checkpoint["witness_public_key"] = base64.b64encode(b"x" * 32).decode("ascii")
        files["witness/checkpoints.jsonl"] = _jsonl(checkpoints)
        receipt["witness_checkpoints"] = checkpoints

    report = _verify_mutation(honest, tmp_path / "wrong-witness-key.zip", mutate, resign=True)
    report = load_and_verify(
        str(tmp_path / "wrong-witness-key.zip"),
        honest.public_key,
        witness_pubkey=honest.witness_public_key,
    )
    assert _code(report, 1) == "E_WITNESS_KEY_MISMATCH"


def test_soundness_claim_without_r5_log_fails(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(_: dict[str, bytes], receipt: dict[str, object]) -> None:
        soundness = receipt["soundness"]
        assert isinstance(soundness, dict)
        soundness["r5_fired"] = True

    report = _verify_mutation(honest, tmp_path / "soundness-claim.zip", mutate, resign=True)
    assert _code(report, 3) == "E_SOUNDNESS_MISMATCH"


def test_twin_count_over_tolerance_fails(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], receipt: dict[str, object]) -> None:
        versions = [json.loads(line) for line in files["state/versions.jsonl"].splitlines()]
        live = [
            line
            for line in versions
            if line.get("status") in {"live", "rederived"} and line.get("value") is not None
        ]
        live[0]["value_hash"] = "0" * 64
        files["twin/twin_manifest.json"] = _json({"comparison": "exact"})
        files["twin/twin_state.jsonl"] = _jsonl(live)
        receipt["twin"] = {"differing_record_keys": 1, "comparison": "exact", "differing": []}

    report = _verify_mutation(
        honest, tmp_path / "twin-over-tolerance.zip", mutate, resign=True, run_twin=True
    )
    assert _code(report, 8) == "E_TWIN_MISMATCH"

    def mutate(_: dict[str, bytes], receipt: dict[str, object]) -> None:
        soundness = receipt["soundness"]
        assert isinstance(soundness, dict)
        soundness["class"] = "unclaimed"

    report = _verify_mutation(honest, tmp_path / "wide-soundness.zip", mutate, resign=True)
    assert _code(report, 3) == "E_SOUNDNESS_MISMATCH"


def test_repaired_set_cannot_mix_clean_record_keys(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], _: dict[str, object]) -> None:
        lines = [json.loads(line) for line in files["state/repaired_after.jsonl"].splitlines()]
        lines[0]["record_key"] = "invoice:INV7"
        files["state/repaired_after.jsonl"] = _jsonl(lines)

    report = _verify_mutation(honest, tmp_path / "mixed-repaired.zip", mutate)
    assert _code(report, 4) == "E_CLEAN_SET_CONTAMINATED"


def test_forward_reference_fails_chain_check(honest: BuiltBundle, tmp_path: Path) -> None:
    def mutate(files: dict[str, bytes], receipt: dict[str, object]) -> None:
        lines = [json.loads(line) for line in files["events.jsonl"].splitlines()]
        lines[1]["payload"]["versions"] = ["version:v_pmt1"]
        lines[1]["payload_hash"] = sha256_jcs(lines[1]["payload"])
        _reseal_events(lines)
        chain = receipt["chain"]
        assert isinstance(chain, dict)
        chain["head_hash"] = lines[-1]["hash"]
        files["events.jsonl"] = _jsonl(lines)

    report = _verify_mutation(honest, tmp_path / "forward-ref.zip", mutate, resign=True)
    assert _code(report, 1) == "E_FORWARD_REF"


def _reseal_events(events: list[dict[str, object]]) -> None:
    previous = "0" * 64
    for event in events:
        event["prev_hash"] = previous
        unsigned = dict(event)
        unsigned.pop("hash", None)
        event["hash"] = sha256_bytes(previous.encode("ascii") + jcs(unsigned))
        previous = event["hash"]


def _verify_mutation(
    source: BuiltBundle,
    destination: Path,
    mutation: object,
    *,
    resign: bool = False,
    run_twin: bool = False,
) -> object:
    path = mutate_bundle(source, destination, mutation, resign=resign)  # type: ignore[arg-type]
    return load_and_verify(str(path), source.public_key, run_twin=run_twin)


def _json(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _jsonl(values: list[object]) -> bytes:
    return b"".join(
        (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        for value in values
    )
