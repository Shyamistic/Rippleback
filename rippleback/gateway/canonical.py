"""Canonical JSON and SHA-256 helpers for argument, result and document hashes.

Canonical JSON is RFC 8785 (JCS), decisions D00-03 and D00-31. `json.dumps` is not a conformant
encoder (it writes the float 1.0 as `1.0`, JCS writes `1`), so nothing in the gateway hashes JSON
any other way.
"""

from __future__ import annotations

import hashlib
from typing import Any, cast

import rfc8785


class CanonicalizationFailed(ValueError):
    """The value is not representable in RFC 8785 JSON (for example an integer above 2**53 - 1)."""


def canonical_json(value: object) -> bytes:
    """Return the RFC 8785 bytes of a JSON value."""
    try:
        return rfc8785.dumps(cast(Any, value))
    except (rfc8785.CanonicalizationError, TypeError) as exc:
        raise CanonicalizationFailed(str(exc)) from exc


def sha256_hex(data: bytes) -> str:
    """Lowercase hex SHA-256, the hash format of every contract."""
    return hashlib.sha256(data).hexdigest()


def json_hash(value: object) -> str:
    """`sha256_hex(canonical_json(value))`."""
    return sha256_hex(canonical_json(value))
