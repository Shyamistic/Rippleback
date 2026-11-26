"""Merkle leaf and root calculations from the receipt contract."""

from __future__ import annotations

from typing import Any

from .canonical import sha256_bytes
from .models import JsonObject

EMPTY_ROOT = "0" * 64


def merkle_root(leaves: list[JsonObject]) -> str:
    ordered = sorted(
        leaves,
        key=lambda leaf: (_utf8(leaf.get("record_key")), _utf8(leaf.get("version_id"))),
    )
    nodes = [_leaf_hash(leaf) for leaf in ordered]
    if not nodes:
        return EMPTY_ROOT
    while len(nodes) > 1:
        next_level: list[bytes] = []
        for index in range(0, len(nodes), 2):
            if index + 1 == len(nodes):
                next_level.append(nodes[index])
            else:
                digest = sha256_bytes(b"\x01" + nodes[index] + nodes[index + 1])
                next_level.append(bytes.fromhex(digest))
        nodes = next_level
    return nodes[0].hex()


def leaf_key(leaf: JsonObject) -> tuple[str, str, str]:
    record_key = leaf.get("record_key")
    version_id = leaf.get("version_id")
    value_hash = leaf.get("value_hash")
    if (
        not isinstance(record_key, str)
        or not isinstance(version_id, str)
        or not isinstance(value_hash, str)
    ):
        raise TypeError("Merkle leaf fields must be strings")
    return record_key, version_id, value_hash


def _leaf_hash(leaf: JsonObject) -> bytes:
    record_key, version_id, value_hash = leaf_key(leaf)
    return bytes.fromhex(
        sha256_bytes(
            b"\x00"
            + record_key.encode("utf-8")
            + b"\x1f"
            + version_id.encode("utf-8")
            + b"\x1f"
            + value_hash.encode("utf-8")
        )
    )


def _utf8(value: Any) -> bytes:
    return value.encode("utf-8") if isinstance(value, str) else b""
