"""Checkpointing: read the ledger, check the chain it has not seen yet, sign the head.

The witness never signs a head it could not check. It recomputes every hash from the event bodies
(contracts/events.schema.json, D00-02), requires the chain to extend its last checkpoint and
re-reads the event at its last checkpoint. If any of that fails it sets an alarm and signs nothing
more: a witness that countersigned a rewritten history would vouch for the rewrite.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

GENESIS_HASH = "0" * 64
PAGE = 1000


class Source(Protocol):
    """A read-only view of the ledger."""

    def head(self) -> tuple[int, str] | None: ...

    def hash_at(self, seq: int) -> str | None: ...

    def events(self, after_seq: int, limit: int) -> Sequence[dict[str, Any]]: ...


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def event_hash(event: dict[str, Any]) -> str:
    body = {key: value for key, value in event.items() if key != "hash"}
    return _sha256(str(event["prev_hash"]).encode("ascii") + rfc8785.dumps(body))


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def load_or_create_key(path: Path) -> Ed25519PrivateKey:
    """The private key lives only in this file, on the witness host's own volume."""
    if path.exists():
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_text("ascii")))
    key = Ed25519PrivateKey.generate()
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="ascii") as handle:
        handle.write(b64(key.private_bytes_raw()) + "\n")
    return key


@dataclass
class Status:
    last_seq: int | None = None
    last_hash: str | None = None
    last_checkpoint_at: str | None = None
    alarm: str | None = None

    def as_json(self) -> dict[str, Any]:
        state = "alarm" if self.alarm else "ok" if self.last_seq is not None else "empty"
        return {
            "status": state,
            "last_seq": self.last_seq,
            "last_hash": self.last_hash,
            "last_checkpoint_at": self.last_checkpoint_at,
            "alarm": self.alarm,
        }


class Witness:
    def __init__(
        self,
        source: Source,
        key: Ed25519PrivateKey,
        gateway_id: str,
        store: Path,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._source = source
        self._key = key
        self.gateway_id = gateway_id
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self.public_key = b64(key.public_key().public_bytes_raw())
        self.status = Status()
        self._count = 0
        for line in self.checkpoints():
            self._count += 1
            self.status.last_seq = int(line["seq"])
            self.status.last_hash = str(line["head_hash"])
            self.status.last_checkpoint_at = str(line["observed_at"])

    def checkpoints(self, gateway_id: str | None = None) -> list[dict[str, Any]]:
        if not self._store.exists():
            return []
        lines = [json.loads(x) for x in self._store.read_text("utf-8").splitlines() if x.strip()]
        return [x for x in lines if gateway_id in (None, x["gateway_id"])]

    def observe(self) -> dict[str, Any] | None:
        """Look at the ledger once. Return the new checkpoint, or None when there is none."""
        with self._lock:
            if self.status.alarm:
                return None
            head = self._source.head()
            if head is None:
                return None
            seq, head_hash = head
            last_seq, last_hash = self.status.last_seq, self.status.last_hash
            if last_seq is not None and last_hash is not None:
                if seq < last_seq:
                    return self._refuse(f"ledger head went back from seq {last_seq} to {seq}")
                if self._source.hash_at(last_seq) != last_hash:
                    return self._refuse(f"the event at witnessed seq {last_seq} was rewritten")
                if seq == last_seq:
                    return None
            problem = self._walk(last_seq or 0, last_hash or GENESIS_HASH, seq, head_hash)
            if problem:
                return self._refuse(problem)
            return self._sign(seq, head_hash)

    def _walk(self, after: int, previous: str, upto: int, head_hash: str) -> str | None:
        cursor = after
        while cursor < upto:
            page = self._source.events(cursor, min(PAGE, upto - cursor))
            if not page:
                return f"no events after seq {cursor}, but the head is {upto}"
            for event in page:
                cursor += 1
                if event["seq"] != cursor:
                    return f"seq gap: expected {cursor}, found {event['seq']}"
                if event["prev_hash"] != previous:
                    return f"chain broken at seq {cursor}: prev_hash does not extend the chain"
                payload_hash = _sha256(rfc8785.dumps(event["payload"]))
                if event["payload_hash"] != payload_hash:
                    return f"payload hash wrong at seq {cursor}"
                if event["hash"] != event_hash(event):
                    return f"event hash wrong at seq {cursor}"
                previous = str(event["hash"])
        return None if previous == head_hash else "the head hash is not the end of the chain"

    def _refuse(self, reason: str) -> dict[str, Any] | None:
        self.status.alarm = reason
        return None

    def _sign(self, seq: int, head_hash: str) -> dict[str, Any]:
        self._count += 1
        observed_at = self._clock().strftime("%Y-%m-%dT%H:%M:%SZ")
        body: dict[str, Any] = {
            "checkpoint_id": f"cp_{self._count:04d}",
            "gateway_id": self.gateway_id,
            "seq": seq,
            "head_hash": head_hash,
            "observed_at": observed_at,
            "witness_public_key": self.public_key,
        }
        checkpoint = {**body, "signature": b64(self._key.sign(rfc8785.dumps(body)))}
        self._store.parent.mkdir(parents=True, exist_ok=True)
        with self._store.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(checkpoint, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.status.last_seq, self.status.last_hash = seq, head_hash
        self.status.last_checkpoint_at = observed_at
        return checkpoint
