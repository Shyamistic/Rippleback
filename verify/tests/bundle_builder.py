"""Build signed contract-only bundles for rb-verify acceptance tests."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rb_verify.canonical import encode_base64, jcs, sha256_bytes, sha256_jcs
from rb_verify.merkle import merkle_root
from rb_verify.models import JsonObject


@dataclass(frozen=True)
class BuiltBundle:
    path: Path
    public_key: str
    private_key: Ed25519PrivateKey
    witness_public_key: str
    witness_private_key: Ed25519PrivateKey


def build_honest_bundle(
    tmp_path: Path, *, open_item: bool = False, redo_effect: bool = False
) -> BuiltBundle:
    root = Path(__file__).parents[2]
    events = _read_json(root / "contracts" / "fixtures" / "events" / "incident_inc_0007.json")
    receipt = _read_json(root / "contracts" / "fixtures" / "receipt" / "receipt_inc_0007.json")
    if redo_effect:
        _append_redo_with_effect(events, receipt)
    private_key = Ed25519PrivateKey.generate()
    public_key = encode_base64(private_key.public_key().public_bytes_raw())

    clean_specs = [
        ("invoice:INV7", "version:v_inv7", {"invoice": "INV7", "status": "approved"}),
        ("invoice:INV11", "version:v_y1", {"invoice": "INV11", "status": "matched"}),
        ("vendor:V2", "version:v_vend2", {"vendor": "V2", "account": "clean"}),
    ]
    repaired_specs = [
        (
            "ledger_entry:LE1",
            "version:v_led2",
            {"entry": "LE1", "debit_minor": 420000, "credit_minor": 420000},
        ),
        ("payment:PMT1", "version:v_pmt2", {"payment": "PMT1", "payee": "clean"}),
        ("vendor_bank_account:VBA1", "version:v_bank2", {"vendor": "VBA1", "account": "original"}),
    ]
    tainted_specs = [
        (
            "vendor_bank_account:VBA1",
            "version:v_bank1",
            {"vendor": "VBA1", "account": "poisoned"},
            "vendor_bank_account",
            1,
        ),
        ("payment:PMT1", "version:v_pmt1", {"payment": "PMT1", "payee": "poisoned"}, "payment", 4),
        (
            "ledger_entry:LE1",
            "version:v_led1",
            {"entry": "LE1", "debit_minor": 420000, "credit_minor": 0},
            "ledger_entry",
            6,
        ),
    ]
    versions: list[JsonObject] = []
    for index, (record_key, version_id, value) in enumerate(clean_specs, 1):
        versions.append(
            _version(record_key, version_id, record_key.split(":", 1)[0], value, index, "live")
        )
    for record_key, version_id, value, table, seq_no in tainted_specs:
        versions.append(_version(record_key, version_id, table, value, seq_no, "superseded"))
    for index, (record_key, version_id, value) in enumerate(repaired_specs, 20):
        versions.append(
            _version(record_key, version_id, record_key.split(":", 1)[0], value, index, "live")
        )
    versions.sort(key=lambda line: (line["seq_no"], line["version_id"]))

    clean_leaves = [
        {"record_key": record_key, "version_id": version_id, "value_hash": sha256_jcs(value)}
        for record_key, version_id, value in clean_specs
    ]
    repaired_leaves = [
        {"record_key": record_key, "version_id": version_id, "value_hash": sha256_jcs(value)}
        for record_key, version_id, value in repaired_specs
    ]
    clean_leaves.sort(key=lambda leaf: (leaf["record_key"], leaf["version_id"]))
    repaired_leaves.sort(key=lambda leaf: (leaf["record_key"], leaf["version_id"]))
    receipt["invariants"] = []
    receipt["clean_set_merkle"] = {
        "leaf_count": len(clean_leaves),
        "root_before": merkle_root(clean_leaves),
        "root_after": merkle_root(clean_leaves),
    }
    receipt["repaired_set_merkle"] = {
        "leaf_count": len(repaired_leaves),
        "root": merkle_root(repaired_leaves),
    }
    originals = {version_id: sha256_jcs(value) for _, version_id, value, _, _ in tainted_specs}
    repaired = {version_id: sha256_jcs(value) for _, version_id, value in repaired_specs}
    for item in receipt["restored_versions"]:
        item["hash_before"] = originals[item["tainted_version"]]
        item["hash_after"] = repaired[item["result_version"]]
    if open_item:
        receipt["effects"] = []
        receipt["open_items"] = [
            {
                "ref": "effect:e_pay1",
                "why": "The external action requires human confirmation.",
                "proposed_action": "Confirm whether the payment should be reversed.",
                "approval": "pending",
            }
        ]
        receipt["counts"]["effects_cancelled"] = 0
        receipt["counts"]["open_items"] = 1

    witness_private_key = Ed25519PrivateKey.generate()
    witness_public_key = encode_base64(witness_private_key.public_key().public_bytes_raw())
    witness = []
    for checkpoint in receipt["witness_checkpoints"]:
        signed = dict(
            checkpoint, gateway_id=receipt["gateway_id"], witness_public_key=witness_public_key
        )
        signed.pop("signature", None)
        signed["signature"] = encode_base64(witness_private_key.sign(jcs(signed)))
        witness.append(signed)
    receipt["witness_checkpoints"] = witness
    receipt["signature"] = _signature(receipt, private_key)
    files: dict[str, bytes] = {
        "receipt.json": _json_bytes(receipt),
        "pubkey.ed25519.b64": (public_key + "\n").encode("ascii"),
        "events.jsonl": _jsonl_bytes(events),
        "state/versions.jsonl": _jsonl_bytes(versions),
        "state/clean_before.jsonl": _jsonl_bytes(clean_leaves),
        "state/clean_after.jsonl": _jsonl_bytes(clean_leaves),
        "state/repaired_after.jsonl": _jsonl_bytes(repaired_leaves),
        "state/invariants.json": _json_bytes({"schema_version": 1, "invariants": []}),
        "bank/statement.json": _json_bytes({"schema_version": 1, "entries": []}),
        "witness/checkpoints.jsonl": _jsonl_bytes(witness),
    }
    name = "honest-open.zip" if open_item else "honest-redo.zip" if redo_effect else "honest.zip"
    path = tmp_path / name
    _write_bundle(path, receipt, files)
    return BuiltBundle(path, public_key, private_key, witness_public_key, witness_private_key)


def mutate_bundle(
    source: BuiltBundle,
    destination: Path,
    mutation: Callable[[dict[str, bytes], JsonObject], None],
    *,
    resign: bool = False,
) -> Path:
    with zipfile.ZipFile(source.path) as archive:
        files = {name: archive.read(name) for name in archive.namelist() if name != "bundle.json"}
    receipt = json.loads(files["receipt.json"].decode("utf-8"))
    mutation(files, receipt)
    if resign:
        receipt["signature"] = _signature(receipt, source.private_key)
    files["receipt.json"] = _json_bytes(receipt)
    _write_bundle(destination, receipt, files)
    return destination


def _append_redo_with_effect(events: list[JsonObject], receipt: JsonObject) -> None:
    """Append a redo of task:t_pay1 that submits a bank.payout under the repair key.

    The fixture redoes tasks but never lets a redo submit an effect. The two events are chained,
    and the receipt head and the witness checkpoint move to the new head."""
    submit = next(event for event in events if event["kind"] == "effect_submit")
    key = f"rb-repair:{receipt['incident_id']}:{receipt['repair_epoch']}:t_pay1:1"
    additions: list[tuple[str, JsonObject]] = [
        (
            "task_start",
            {
                "task": "task:t_pay1_r1",
                "role": "payments",
                "config_version": "cfg_1",
                "context_id": "ctx_t_pay1_r1",
                "parent_message": None,
                "redo_of": "task:t_pay1",
            },
        ),
        ("effect_submit", dict(submit["payload"], effect="effect:e_pay1_r1", idempotency_key=key)),
    ]
    for kind, payload in additions:
        previous = events[-1]
        event: JsonObject = {
            "seq": previous["seq"] + 1,
            "ts": previous["ts"],
            "agent_id": "payments",
            "task_id": "t_pay1_r1",
            "kind": kind,
            "payload": payload,
            "payload_hash": sha256_jcs(payload),
            "prev_hash": previous["hash"],
        }
        event["hash"] = sha256_bytes(previous["hash"].encode("ascii") + jcs(event))
        events.append(event)
    head = events[-1]
    receipt["log_range"]["to_seq"] = head["seq"]
    receipt["chain"].update(head_seq=head["seq"], head_hash=head["hash"], event_count=len(events))
    receipt["witness_checkpoints"][0].update(seq=head["seq"], head_hash=head["hash"])


def _version(
    record_key: str,
    version_id: str,
    table: str,
    value: JsonObject,
    seq_no: int,
    status: str,
) -> JsonObject:
    return {
        "version_id": version_id,
        "record_key": record_key,
        "table": table,
        "seq_no": seq_no,
        "value_hash": sha256_jcs(value),
        "value": value,
        "prev_version_id": None,
        "writer_event_seq": seq_no,
        "status": status,
        "rederived_from": None,
        "epoch": 1 if seq_no >= 20 else 0,
    }


def _signature(receipt: JsonObject, private_key: Ed25519PrivateKey) -> JsonObject:
    unsigned = dict(receipt)
    unsigned.pop("signature", None)
    public_key = encode_base64(private_key.public_key().public_bytes_raw())
    return {
        "algorithm": "Ed25519",
        "public_key": public_key,
        "key_id": "test-generated",
        "value": encode_base64(private_key.sign(jcs(unsigned))),
    }


def _write_bundle(path: Path, receipt: JsonObject, files: dict[str, bytes]) -> None:
    gateway_id = receipt["gateway_id"]
    manifest: list[JsonObject] = []
    for name in sorted(files):
        entry: JsonObject = {"path": name, "sha256": sha256(files[name]).hexdigest()}
        if name.endswith(".jsonl"):
            entry["lines"] = len(files[name].splitlines())
        manifest.append(entry)
    metadata: JsonObject = {
        "schema_version": 1,
        "bundle_id": "bnd_test_generated",
        "incident_id": receipt["incident_id"],
        "run_id": receipt["run_id"],
        "gateway_id": gateway_id,
        "mode": receipt["mode"],
        "created_at": receipt["generated_at"],
        "log_range": receipt["log_range"],
        "files": manifest,
        "contracts": {
            "events": "contracts/events.schema.json@1",
            "receipt": "contracts/receipt.schema.json@1",
            "closure": "contracts/closure_spec.md@1",
        },
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bundle.json", _json_bytes(metadata))
        for name in sorted(files):
            archive.writestr(name, files[name])


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _jsonl_bytes(values: list[JsonObject]) -> bytes:
    return b"".join(
        (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        for value in values
    )
