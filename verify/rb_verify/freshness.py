"""Receipt freshness: compare the receipt's head with a reference head (bundle.md section 6.1)."""

from __future__ import annotations

import re
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .canonical import decode_base64
from .chain import ChainView, _jcs_event, _read_witness_key
from .models import JsonObject

NOT_REQUESTED: JsonObject = {"requested": False, "result": "skipped"}
_HEAD = re.compile(r"^([1-9][0-9]*):([0-9a-f]{64})$")


class FreshnessUsageError(ValueError):
    """The freshness options contradict each other (exit code 3)."""


def check_usage(current_head: str | None, from_witness: bool, max_lag: int | None) -> None:
    if current_head is not None and from_witness:
        raise FreshnessUsageError("--current-head and --fresh-from-witness cannot be combined")
    if max_lag is not None and current_head is None and not from_witness:
        raise FreshnessUsageError("--max-lag needs --current-head or --fresh-from-witness")
    if max_lag is not None and max_lag < 0:
        raise FreshnessUsageError("--max-lag must not be negative")


def evaluate(
    receipt: JsonObject,
    chain_view: ChainView,
    gateway_id: Any,
    *,
    chain_ok: bool,
    current_head: str | None,
    from_witness: bool,
    witness: list[JsonObject] | None,
    witness_pubkey: str | None,
    max_lag: int,
    from_seq: int | None,
) -> JsonObject:
    """The `freshness` object of the report. Only called when a reference was asked for."""
    source = "current_head" if current_head is not None else "witness"
    base: JsonObject = {"requested": True, "source": source, "max_lag": max_lag}

    def fail(code: str, detail: str, **more: Any) -> JsonObject:
        return {**base, **more, "result": "fail", "detail": detail, "code": code}

    chain = receipt.get("chain")
    head = chain.get("head_seq") if isinstance(chain, dict) else None
    head_hash = chain.get("head_hash") if isinstance(chain, dict) else None
    if isinstance(head, bool) or not isinstance(head, int) or not isinstance(head_hash, str):
        return fail("E_FRESHNESS_UNVERIFIABLE", "the receipt has no readable chain head")
    base["receipt_head_seq"] = head
    if not chain_ok:
        return fail("E_FRESHNESS_UNVERIFIABLE", "the chain could not be recomputed (check 1)")
    if current_head is not None:
        parsed = _HEAD.match(current_head.strip().lower())
        if parsed is None:
            return fail("E_FRESHNESS_UNVERIFIABLE", "--current-head must be SEQ:HASH (64 hex)")
        reference = (int(parsed.group(1)), parsed.group(2))
    else:
        found = _witness_reference(witness, gateway_id, witness_pubkey)
        if isinstance(found, str):
            return fail("E_FRESHNESS_UNVERIFIABLE", found)
        reference = found
    seq, digest = reference
    base["reference_seq"] = seq
    if seq > head:
        lag = seq - head
        base["lag"] = lag
        if lag > max_lag:
            return fail(
                "E_RECEIPT_STALE",
                f"the receipt ends at seq {head}; the reference is at {seq}, {lag} events later "
                f"(allowed {max_lag})",
            )
        return {**base, "result": "pass", "detail": f"{lag} events behind, within {max_lag}"}
    expected = head_hash if seq == head else chain_view.hashes.get(seq)
    base["lag"] = 0
    if expected is None:
        if current_head is not None:
            return fail("E_RECEIPT_AHEAD", f"the reference seq {seq} is older than the receipt")
        if from_seq is not None and seq >= from_seq:
            return fail("E_FRESHNESS_UNVERIFIABLE", f"no chain hash at seq {seq}")
        return {
            **base,
            "result": "pass",
            "detail": f"the receipt is newer than the reference (seq {seq}); hash not comparable",
        }
    if expected != digest:
        return fail("E_RECEIPT_FORK", f"the chain hash at seq {seq} differs from the reference")
    if current_head is not None and seq < head:
        return fail("E_RECEIPT_AHEAD", f"the reference seq {seq} is older than the receipt")
    detail = (
        "the receipt ends at the reference head"
        if seq == head
        else (f"the receipt is newer than the reference (seq {seq}); hashes agree")
    )
    return {**base, "result": "pass", "detail": detail}


def _witness_reference(
    witness: list[JsonObject] | None,
    gateway_id: Any,
    witness_pubkey: str | None,
) -> tuple[int, str] | str:
    """The newest checkpoint of this gateway whose signature verifies, or the reason there is none."""
    if witness_pubkey is None:
        return "a witness reference needs --witness-pubkey: an unauthenticated head proves nothing"
    if witness is None:
        return "a witness reference needs --witness URL"
    try:
        pinned = _read_witness_key(witness_pubkey)
        key = Ed25519PublicKey.from_public_bytes(pinned)
    except (ValueError, TypeError, OSError):
        return "the pinned witness key cannot be read"
    best: tuple[int, str] | None = None
    for checkpoint in witness:
        seq, digest = checkpoint.get("seq"), checkpoint.get("head_hash")
        if checkpoint.get("gateway_id") != gateway_id or isinstance(seq, bool):
            continue
        if not isinstance(seq, int) or not isinstance(digest, str):
            continue
        try:
            if decode_base64(str(checkpoint.get("witness_public_key"))) != pinned:
                continue
            unsigned = {k: v for k, v in checkpoint.items() if k != "signature"}
            key.verify(decode_base64(str(checkpoint.get("signature"))), _jcs_event(unsigned))
        except (ValueError, TypeError, InvalidSignature, UnicodeError):
            continue
        if best is None or seq > best[0]:
            best = (seq, digest)
    return best if best is not None else "no signed checkpoint of this gateway under the pinned key"
