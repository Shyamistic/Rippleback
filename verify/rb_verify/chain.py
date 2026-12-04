"""Independent verification of the sealed event chain."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .bundle import Bundle, BundleError
from .canonical import decode_base64, sha256_bytes, sha256_jcs
from .models import CheckResult, JsonObject

ZERO_HASH = "0" * 64


@dataclass(frozen=True)
class ChainView:
    events: list[JsonObject]
    hashes: dict[int, str]


def check_chain(
    bundle: Bundle,
    receipt: JsonObject,
    checkpoints: list[JsonObject],
    witness_pubkey: str | None = None,
    *,
    from_host: bool = False,
) -> tuple[CheckResult, ChainView]:
    """Validate event order, payload hashes, chain hashes and witness observations."""
    try:
        events = bundle.json_lines("events.jsonl")
    except BundleError as exc:
        return _failure(exc.code, exc.detail), ChainView([], {})

    log_range = receipt.get("log_range")
    chain = receipt.get("chain")
    if not isinstance(log_range, dict) or not isinstance(chain, dict):
        return _failure("E_CHAIN_BROKEN", "receipt chain metadata is incomplete"), ChainView([], {})
    from_seq = _integer(log_range.get("from_seq"))
    to_seq = _integer(log_range.get("to_seq"))
    if from_seq is None or to_seq is None or from_seq > to_seq:
        return _failure("E_SEQ_GAP", "receipt log range is invalid"), ChainView([], {})

    if from_host:
        checkpoints = _host_checkpoints(bundle, checkpoints, from_seq, to_seq)
    expected = list(range(from_seq, to_seq + 1))
    observed: list[int] = []
    for event in events:
        seq = _integer(event.get("seq"))
        if seq is None:
            return _failure("E_SEQ_GAP", "an event has no integer sequence"), ChainView([], {})
        observed.append(seq)
    if sorted(observed) != expected or len(observed) != len(expected):
        observed_set = set(observed)
        if any(
            _integer(checkpoint.get("seq")) not in observed_set
            for checkpoint in checkpoints
            if isinstance(checkpoint, dict)
        ):
            return _failure(
                "E_WITNESS_MISMATCH", "a witness checkpoint is outside the exported chain"
            ), ChainView([], {})
        return _failure(
            "E_SEQ_GAP", f"expected contiguous sequence {from_seq}..{to_seq}"
        ), ChainView([], {})
    if observed != expected:
        return _failure("E_CHAIN_BROKEN", "events are not in ascending sequence order"), ChainView(
            [], {}
        )

    hashes: dict[int, str] = {}
    previous = chain.get("genesis_prev_hash")
    if not isinstance(previous, str):
        return _failure("E_CHAIN_BROKEN", "receipt has no genesis previous hash"), ChainView([], {})
    for event in events:
        seq = _integer(event.get("seq"))
        assert seq is not None
        event_prev = event.get("prev_hash")
        event_hash = event.get("hash")
        payload = event.get("payload")
        payload_hash = event.get("payload_hash")
        if not isinstance(event_prev, str) or not isinstance(event_hash, str):
            return _failure("E_CHAIN_BROKEN", f"chain fields missing at seq {seq}"), ChainView(
                [], {}
            )
        if event_prev != previous:
            return _failure("E_CHAIN_BROKEN", f"previous hash mismatch at seq {seq}"), ChainView(
                [], {}
            )
        if not isinstance(payload, dict) or not isinstance(payload_hash, str):
            return _failure("E_CHAIN_BROKEN", f"payload fields missing at seq {seq}"), ChainView(
                [], {}
            )
        try:
            payload_digest = sha256_jcs(payload)
        except (TypeError, ValueError, OverflowError) as exc:
            return _failure("E_CHAIN_BROKEN", f"invalid payload at seq {seq}: {exc}"), ChainView(
                [], {}
            )
        if payload_digest != payload_hash:
            return _failure("E_CHAIN_BROKEN", f"payload hash mismatch at seq {seq}"), ChainView(
                [], {}
            )
        if event.get("payload_ref") is not None and not _check_out_of_line_payload(bundle, event):
            return _failure(
                "E_CHAIN_BROKEN", f"out-of-line payload mismatch at seq {seq}"
            ), ChainView([], {})
        unsigned = dict(event)
        unsigned.pop("hash", None)
        try:
            computed = sha256_bytes(event_prev.encode("ascii") + _jcs_event(unsigned))
        except (UnicodeError, TypeError, ValueError, OverflowError) as exc:
            return _failure(
                "E_CHAIN_BROKEN", f"invalid chain encoding at seq {seq}: {exc}"
            ), ChainView([], {})
        if computed != event_hash:
            return _failure("E_CHAIN_BROKEN", f"event hash mismatch at seq {seq}"), ChainView(
                [], {}
            )
        hashes[seq] = event_hash
        previous = event_hash

    head_seq = _integer(chain.get("head_seq"))
    event_count = _integer(chain.get("event_count"))
    if head_seq != to_seq or event_count != len(events):
        return _failure(
            "E_CHAIN_BROKEN", "receipt chain head does not describe events.jsonl"
        ), ChainView(events, hashes)
    if chain.get("head_hash") != previous:
        return _failure(
            "E_CHAIN_BROKEN", "receipt head hash does not match the recomputed head"
        ), ChainView(events, hashes)

    forward_error = _forward_reference_error(bundle, events)
    if forward_error is not None:
        return _failure("E_FORWARD_REF", forward_error), ChainView(events, hashes)
    witness_error = _witness_error(
        bundle, receipt, checkpoints, hashes, from_seq, to_seq, witness_pubkey, from_host=from_host
    )
    if witness_error is not None:
        witness_code = (
            "E_WITNESS_KEY_MISMATCH"
            if "key mismatch" in witness_error
            else "E_WITNESS_SIGNATURE_INVALID"
            if "signature invalid" in witness_error
            else "E_WITNESS_MISMATCH"
        )
        return _failure(witness_code, witness_error), ChainView(events, hashes)
    if not checkpoints:
        return (
            CheckResult(1, "chain", "warn", f"{len(events)} events; no witness checkpoints"),
            ChainView(events, hashes),
        )
    return (
        CheckResult(
            1, "chain", "pass", f"{len(events)} events, head matches {len(checkpoints)} checkpoints"
        ),
        ChainView(events, hashes),
    )


def _forward_reference_error(bundle: Bundle, events: list[JsonObject]) -> str | None:
    try:
        versions = bundle.json_lines("state/versions.jsonl")
    except BundleError:
        return None
    table_ids = {
        version.get("version_id"): version
        for version in versions
        if isinstance(version.get("version_id"), str)
    }
    written_at = {
        event.get("payload", {}).get("version"): event.get("seq")
        for event in events
        if event.get("kind") == "write" and isinstance(event.get("payload"), dict)
    }
    for event in events:
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        refs: list[str] = []
        if event.get("kind") == "read":
            refs = [ref for ref in payload.get("versions", []) if isinstance(ref, str)]
        elif event.get("kind") == "predicate_read":
            refs = [ref for ref in payload.get("result_versions", []) if isinstance(ref, str)]
        for ref in refs:
            if ref not in table_ids:
                continue
            write_seq = written_at.get(ref)
            if isinstance(write_seq, int) and write_seq >= event.get("seq", 0):
                return f"{event.get('kind')} at seq {event.get('seq')} names {ref} written at seq {write_seq}"
    return None


def _witness_error(
    bundle: Bundle,
    receipt: JsonObject,
    checkpoints: list[JsonObject],
    hashes: dict[int, str],
    from_seq: int,
    to_seq: int,
    witness_pubkey: str | None = None,
    *,
    from_host: bool = False,
) -> str | None:
    if from_host and not checkpoints:
        return "the witness holds no checkpoint for this gateway inside the exported chain"
    receipt_checkpoints = receipt.get("witness_checkpoints")
    if isinstance(receipt_checkpoints, list) and checkpoints:
        receipt_ids = {
            item.get("checkpoint_id") for item in receipt_checkpoints if isinstance(item, dict)
        }
        witness_ids = {item.get("checkpoint_id") for item in checkpoints}
        if from_host and not receipt_ids <= witness_ids:
            return "the witness does not hold every checkpoint the receipt cites"
        if not from_host and receipt_ids != witness_ids:
            return "witness checkpoint ids differ from the receipt"
    gateway_id = bundle.metadata.get("gateway_id")
    for checkpoint in checkpoints:
        seq = _integer(checkpoint.get("seq"))
        if seq is None or seq < from_seq or seq > to_seq or seq not in hashes:
            return f"checkpoint is outside the exported chain at seq {seq}"
        if checkpoint.get("gateway_id") != gateway_id:
            return f"checkpoint gateway differs at seq {seq}"
        if checkpoint.get("head_hash") != hashes[seq]:
            return f"checkpoint head differs at seq {seq}"
        if witness_pubkey is not None:
            try:
                pinned = _read_witness_key(witness_pubkey)
                supplied = decode_base64(str(checkpoint.get("witness_public_key")))
                receipt_signature = receipt.get("signature", {})
                receipt_key = (
                    decode_base64(str(receipt_signature.get("public_key")))
                    if isinstance(receipt_signature, dict)
                    else b""
                )
                if supplied != pinned or supplied == receipt_key:
                    return f"witness key mismatch at seq {seq}"
                signature = decode_base64(str(checkpoint.get("signature")))
                unsigned = dict(checkpoint)
                unsigned.pop("signature", None)
                Ed25519PublicKey.from_public_bytes(pinned).verify(signature, _jcs_event(unsigned))
            except (ValueError, TypeError, InvalidSignature, UnicodeError):
                return f"witness signature invalid at seq {seq}"
    return None


def _host_checkpoints(
    bundle: Bundle, checkpoints: list[JsonObject], from_seq: int, to_seq: int
) -> list[JsonObject]:
    """Keep what a live witness host holds for this gateway inside the exported range.

    A host serves every checkpoint it has signed, including those after the bundle's head and
    those of other gateways; neither can be compared with this bundle's chain."""
    gateway_id = bundle.metadata.get("gateway_id")
    kept: list[JsonObject] = []
    for checkpoint in checkpoints:
        seq = _integer(checkpoint.get("seq"))
        if (
            checkpoint.get("gateway_id") == gateway_id
            and seq is not None
            and from_seq <= seq <= to_seq
        ):
            kept.append(checkpoint)
    return kept


def _read_witness_key(argument: str) -> bytes:
    path = __import__("pathlib").Path(argument)
    value = path.read_text(encoding="ascii").strip() if path.is_file() else argument.strip()
    return decode_base64(value)


def _check_out_of_line_payload(bundle: Bundle, event: JsonObject) -> bool:
    reference = event.get("payload_ref")
    if not isinstance(reference, str):
        return False
    candidates = [reference]
    if not reference.startswith("payloads/"):
        candidates.append(f"payloads/{reference}")
        if not reference.endswith(".json"):
            candidates.append(f"payloads/{reference}.json")
    for name in candidates:
        if name not in bundle.files:
            continue
        try:
            import json

            value: Any = json.loads(bundle.files[name].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return False
        return sha256_jcs(value) == event.get("payload_hash")
    return False


def _jcs_event(event: JsonObject) -> bytes:
    from .canonical import jcs

    return jcs(event)


def _integer(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _failure(code: str, detail: str) -> CheckResult:
    return CheckResult(1, "chain", "fail", detail, code)
