"""RFC 8785 hashing and sealing for ledger events."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, cast

import rfc8785

from .models import EventIn, EventMapping

GENESIS_HASH = "0" * 64


def canonical_json(value: object) -> bytes:
    """Encode a JSON value with RFC 8785 JSON Canonicalization Scheme."""
    return rfc8785.dumps(cast(Any, value))


def sha256_hex(value: bytes) -> str:
    """Return lowercase hexadecimal SHA-256."""
    return hashlib.sha256(value).hexdigest()


def payload_hash(payload: object) -> str:
    """Hash a payload exactly as required by D00-02."""
    return sha256_hex(canonical_json(payload))


def event_hash(event: EventMapping) -> str:
    """Hash a sealed event body excluding its stored ``hash`` field."""
    previous = event.get("prev_hash")
    if not isinstance(previous, str):
        raise ValueError("event prev_hash must be a string")
    without_hash = {key: value for key, value in event.items() if key != "hash"}
    return sha256_hex(previous.encode("ascii") + canonical_json(without_hash))


def _body_from_input(event: EventIn | EventMapping) -> dict[str, object]:
    if isinstance(event, EventIn):
        return event.to_body()
    body = dict(event)
    forbidden = {key for key in ("seq", "payload_hash", "prev_hash", "hash") if key in body}
    if forbidden:
        names = ", ".join(sorted(forbidden))
        raise ValueError(f"append input contains sealed field(s): {names}")
    payload = body.get("payload")
    if not isinstance(payload, Mapping):
        raise TypeError("event payload must be a JSON object")
    ts = body.get("ts")
    kind = body.get("kind")
    if not isinstance(ts, str) or not isinstance(kind, str):
        raise TypeError("event input requires string ts and kind")
    body.setdefault("agent_id", None)
    body.setdefault("task_id", None)
    return body


def seal_event(event: EventIn | EventMapping, seq: int, previous_hash: str) -> dict[str, object]:
    """Add sequence, payload digest, previous hash and chain hash to an event body."""
    if seq < 1:
        raise ValueError("event sequence must be positive")
    if len(previous_hash) != 64:
        raise ValueError("previous hash must be a SHA-256 hexadecimal digest")
    body = _body_from_input(event)
    body["seq"] = seq
    body["payload_hash"] = payload_hash(body["payload"])
    body["prev_hash"] = previous_hash
    body["hash"] = event_hash(body)
    return body


def verify_sealed_event(
    event: EventMapping, expected_seq: int, expected_previous: str
) -> tuple[str, ...]:
    """Return deterministic validation errors for one sealed event."""
    errors: list[str] = []
    seq = event.get("seq")
    if seq != expected_seq:
        errors.append(f"sequence {seq!r} is not expected {expected_seq}")
    previous = event.get("prev_hash")
    if previous != expected_previous:
        errors.append(f"prev_hash {previous!r} does not match {expected_previous}")
    actual_payload_hash = event.get("payload_hash")
    try:
        computed_payload_hash = payload_hash(event["payload"])
    except (KeyError, TypeError, ValueError) as exc:
        errors.append(f"payload cannot be hashed: {exc}")
    else:
        if actual_payload_hash != computed_payload_hash:
            errors.append(
                f"payload_hash {actual_payload_hash!r} does not match {computed_payload_hash}"
            )
    actual_hash = event.get("hash")
    try:
        computed_hash = event_hash(event)
    except (TypeError, ValueError) as exc:
        errors.append(f"event cannot be hashed: {exc}")
    else:
        if actual_hash != computed_hash:
            errors.append(f"hash {actual_hash!r} does not match {computed_hash}")
    return tuple(errors)
