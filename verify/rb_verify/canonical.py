"""RFC 8785 canonical JSON and digest helpers."""

from __future__ import annotations

import base64
import hashlib
from typing import Any

import rfc8785


def jcs(value: Any) -> bytes:
    """Return the RFC 8785 UTF-8 representation of a JSON value."""
    encoded = rfc8785.dumps(value)
    if isinstance(encoded, bytes):
        return encoded
    return encoded.encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_jcs(value: Any) -> str:
    return sha256_bytes(jcs(value))


def decode_base64(value: str) -> bytes:
    return base64.b64decode(value.encode("ascii"), validate=True)


def encode_base64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")
