"""Caller identity for the proxy: the agent's own gateway task token (W18).

The agent sends the task token the gateway issued it (`Authorization: Bearer ...`). The proxy
verifies the EdDSA signature with the gateway's public key, so it can check tokens but never mint
them. The caller is `agent_id` and `task_id` from the verified claims, which is what makes metering
and the hygiene check unforgeable by an agent. A token without a `task_id` is refused.
"""

from __future__ import annotations

import base64
import binascii
from typing import Final

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .types import Caller

ALGORITHM: Final = "EdDSA"


class AuthError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _b64(encoded: str) -> bytes:
    padded = encoded.strip() + "=" * (-len(encoded.strip()) % 4)
    try:
        return base64.urlsafe_b64decode(padded.replace("+", "-").replace("/", "_"))
    except (binascii.Error, ValueError) as error:
        raise ValueError("not base64") from error


def public_key_b64(signing_key_b64: str) -> str:
    """The base64 public key for a base64 Ed25519 seed (`RB_SIGNING_KEY`), for ops scripts."""
    private = Ed25519PrivateKey.from_private_bytes(_b64(signing_key_b64))
    raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return base64.b64encode(raw).decode("ascii")


class TokenAuthenticator:
    def __init__(self, public_key_b64_value: str | None, audience: str) -> None:
        self._audience = audience
        self._key: Ed25519PublicKey | None = None
        if public_key_b64_value:
            self._key = Ed25519PublicKey.from_public_bytes(_b64(public_key_b64_value))

    def authenticate(self, authorization: str | None) -> Caller:
        if self._key is None:
            raise AuthError(503, "the proxy has no RB_TOKEN_PUBLIC_KEY, so it accepts no callers")
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AuthError(401, "a task token is required (Authorization: Bearer ...)")
        try:
            claims = jwt.decode(
                token.strip(),
                self._key,
                algorithms=[ALGORITHM],
                audience=self._audience,
                options={"require": ["exp", "iat", "aud", "agent_id"]},
            )
        except jwt.PyJWTError as error:
            raise AuthError(401, f"the token was rejected: {type(error).__name__}") from error
        agent, task = claims.get("agent_id"), claims.get("task_id")
        if not isinstance(agent, str) or not isinstance(task, str) or not task:
            raise AuthError(401, "a task-scoped token is required")
        return Caller(agent, task, str(claims.get("role", "")))
