"""Merkle roots (decision D00-14), Ed25519 signing (D00-15) and the local witness signer.

The rules are those of `receipt.schema.json`: leaf = SHA-256(0x00 || record_key || 0x1F ||
version_id || 0x1F || value_hash), leaves sorted by record key then version id, node =
SHA-256(0x01 || left || right) over the 32-byte digests, an odd node promoted unchanged, the root
of nothing 64 zeros. A signature is Ed25519 over the JCS encoding of the receipt without its
`signature` member. Keys are generated at run time; no key is ever written into the repository.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

EMPTY_ROOT = "0" * 64


def jcs(value: object) -> bytes:
    """The RFC 8785 encoding of a JSON value."""
    encoded: Any = rfc8785.dumps(value)  # type: ignore[arg-type]
    return encoded if isinstance(encoded, bytes) else str(encoded).encode("utf-8")


def sha256_jcs(value: object) -> str:
    """SHA-256 of the JCS encoding: the `value_hash` of a record value (null for a tombstone)."""
    return hashlib.sha256(jcs(value)).hexdigest()


def b64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def leaf_hash(leaf: Mapping[str, str]) -> bytes:
    body = b"\x1f".join(
        part.encode("utf-8")
        for part in (leaf["record_key"], leaf["version_id"], leaf["value_hash"])
    )
    return hashlib.sha256(b"\x00" + body).digest()


def merkle_root(leaves: Sequence[Mapping[str, str]]) -> str:
    """The Merkle root of the leaves, whatever order they come in."""
    ordered = sorted(
        leaves, key=lambda x: (x["record_key"].encode("utf-8"), x["version_id"].encode("utf-8"))
    )
    nodes = [leaf_hash(leaf) for leaf in ordered]
    if not nodes:
        return EMPTY_ROOT
    while len(nodes) > 1:
        paired = [
            hashlib.sha256(b"\x01" + nodes[i] + nodes[i + 1]).digest()
            for i in range(0, len(nodes) - 1, 2)
        ]
        if len(nodes) % 2:
            paired.append(nodes[-1])
        nodes = paired
    return nodes[0].hex()


def public_key_b64(key: Ed25519PrivateKey) -> str:
    return b64(key.public_key().public_bytes_raw())


def sign_receipt(receipt: Mapping[str, Any], key: Ed25519PrivateKey, key_id: str) -> dict[str, str]:
    """The `signature` object for a receipt that has no signature yet."""
    unsigned = {name: value for name, value in receipt.items() if name != "signature"}
    return {
        "algorithm": "Ed25519",
        "public_key": public_key_b64(key),
        "key_id": key_id,
        "value": b64(key.sign(jcs(unsigned))),
    }


class LocalWitness:
    """A witness with its own key, in the gateway's process. It stands in for the witness host of
    bundle.md section 6 in sim mode: its key differs from the receipt key, and a verifier pins it
    with `--witness-pubkey`. A real run uses the remote witness instead."""

    def __init__(self, gateway_id: str) -> None:
        self.gateway_id = gateway_id
        self.key = Ed25519PrivateKey.generate()
        self._n = 0

    @property
    def public_key(self) -> str:
        return public_key_b64(self.key)

    def checkpoint(self, seq: int, head_hash: str, observed_at: str) -> dict[str, Any]:
        self._n += 1
        body: dict[str, Any] = {
            "checkpoint_id": f"cp_{self._n:04d}",
            "gateway_id": self.gateway_id,
            "seq": seq,
            "head_hash": head_hash,
            "observed_at": observed_at,
            "witness_public_key": self.public_key,
        }
        return {**body, "signature": b64(self.key.sign(jcs(body)))}
