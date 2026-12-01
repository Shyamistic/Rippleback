"""Per-agent gateway tokens (contracts/tools.md section 1, plan section 3.11).

A token is a JWT signed with the gateway's Ed25519 key (`alg: EdDSA`). Claims: `agent_id`, `role`,
`aud` (this gateway's identifier), `task_id` when the token is task-scoped, `iat`, `exp` (at most
15 minutes after `iat`), `iss`, `sub` and `jti`. The gateway rejects a token whose signature or
audience is wrong, that has expired, whose agent is not the agent the connection declared, or
whose agent is suspended (quarantine). Tokens are never forwarded to tool servers.

Expiry is checked against the injectable clock, not by PyJWT, so tests can move time.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .sources import Clock, IdSource, epoch_seconds

MAX_LIFETIME_SECONDS: Final = 15 * 60
ALGORITHM: Final = "EdDSA"
IMPLICIT_MODE: Final = "implicit"
CLOCK_SKEW_SECONDS: Final = 30
IDENTIFIER: Final = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_REQUIRED_CLAIMS: Final = ["aud", "exp", "iat", "jti", "agent_id", "role"]
_CACHE_SIZE: Final = 4096


class RejectReason(StrEnum):
    MISSING = "missing"
    MALFORMED = "malformed"
    BAD_SIGNATURE = "bad_signature"
    WRONG_AUDIENCE = "wrong_audience"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    LIFETIME_TOO_LONG = "lifetime_too_long"
    OTHER_AGENT = "other_agent"
    SUSPENDED = "suspended"


_FORBIDDEN: Final = frozenset({RejectReason.OTHER_AGENT, RejectReason.SUSPENDED})


class TokenRejected(Exception):
    """The token failed a check. `reason` is what the `bypass_attempt` event records."""

    def __init__(self, reason: RejectReason, detail: str) -> None:
        super().__init__(f"{reason.value}: {detail}")
        self.reason = reason
        self.detail = detail

    @property
    def http_status(self) -> int:
        """401 when the token itself is bad, 403 when it is valid but not usable here."""
        return 403 if self.reason in _FORBIDDEN else 401


@dataclass(frozen=True, slots=True)
class AgentIdentity:
    """Who is calling, as established by a verified token."""

    agent_id: str
    role: str
    task_id: str | None
    token_id: str
    expires_at: int
    implicit: bool = False


@dataclass(frozen=True, slots=True)
class IssuedToken:
    token: str
    identity: AgentIdentity
    issued_at: int


def load_signing_key(encoded: str | None) -> tuple[Ed25519PrivateKey, bool]:
    """Decode a base64 32-byte Ed25519 seed, or generate a key when none is configured.

    Returns the key and whether it was generated. A generated key lives only in this process, so
    every token becomes invalid when the gateway restarts.
    """
    if not encoded:
        return Ed25519PrivateKey.generate(), True
    padded = encoded.strip() + "=" * (-len(encoded.strip()) % 4)
    try:
        seed = base64.urlsafe_b64decode(padded.replace("+", "-").replace("/", "_"))
    except (binascii.Error, ValueError) as exc:
        raise ValueError("RB_SIGNING_KEY is not base64") from exc
    if len(seed) != 32:
        raise ValueError("RB_SIGNING_KEY must decode to a 32-byte Ed25519 seed")
    return Ed25519PrivateKey.from_private_bytes(seed), False


def _require_identifier(name: str, value: object) -> str:
    if not isinstance(value, str) or not IDENTIFIER.match(value):
        raise ValueError(f"{name} must match [A-Za-z0-9._-]{{1,128}}")
    return value


class TokenService:
    """Issues and verifies agent tokens for one gateway audience."""

    def __init__(
        self, *, audience: str, signing_key: Ed25519PrivateKey, clock: Clock, ids: IdSource
    ) -> None:
        self.audience = audience
        self._key = signing_key
        self._public = signing_key.public_key()
        self._clock = clock
        self._ids = ids
        self._suspended: set[str] = set()
        self.exempt_tasks: set[str] = set()
        self.on_suspension_change: Callable[[], None] | None = None
        """Tasks of a repair epoch: a quarantine does not stop them (see `Containment`)."""
        # Signature-verified claims by token string. A token is immutable, so a cache hit skips
        # only the EdDSA check; expiry, agent and suspension are checked on every call.
        self._verified: dict[str, tuple[AgentIdentity, int]] = {}

    def issue(
        self,
        agent_id: str,
        role: str,
        *,
        task_id: str | None = None,
        ttl_seconds: int = MAX_LIFETIME_SECONDS,
        implicit: bool = False,
    ) -> IssuedToken:
        _require_identifier("agent_id", agent_id)
        _require_identifier("role", role)
        if task_id is not None:
            _require_identifier("task_id", task_id)
        if implicit and task_id is not None:
            raise ValueError("an implicit credential is not task-scoped")
        if not 0 < ttl_seconds <= MAX_LIFETIME_SECONDS:
            raise ValueError(f"ttl_seconds must be in 1..{MAX_LIFETIME_SECONDS}")
        now = epoch_seconds(self._clock.now())
        token_id = self._ids.next("tok")
        claims: dict[str, Any] = {
            "iss": self.audience,
            "aud": self.audience,
            "sub": agent_id,
            "agent_id": agent_id,
            "role": role,
            "iat": now,
            "exp": now + ttl_seconds,
            "jti": token_id,
        }
        if task_id is not None:
            claims["task_id"] = task_id
        if implicit:
            claims["mode"] = IMPLICIT_MODE
        token = jwt.encode(claims, self._key, algorithm=ALGORITHM, headers={"typ": "JWT"})
        identity = AgentIdentity(agent_id, role, task_id, token_id, now + ttl_seconds, implicit)
        return IssuedToken(token, identity, now)

    def verify(
        self, token: str | None, *, declared_agent: str, allow_suspended: bool = False
    ) -> AgentIdentity:
        """Return the caller's identity or raise `TokenRejected`."""
        if not token:
            raise TokenRejected(RejectReason.MISSING, "no bearer token")
        cached = self._verified.get(token)
        if cached is None:
            cached = self._identity(self._decode(token))
            if len(self._verified) >= _CACHE_SIZE:
                self._verified.pop(next(iter(self._verified)))
            self._verified[token] = cached
        identity, issued_at = cached
        now = epoch_seconds(self._clock.now())
        if identity.expires_at <= now:
            raise TokenRejected(RejectReason.EXPIRED, f"token expired at {identity.expires_at}")
        if issued_at > now + CLOCK_SKEW_SECONDS:
            raise TokenRejected(RejectReason.NOT_YET_VALID, f"token issued at {issued_at}")
        if identity.expires_at - issued_at > MAX_LIFETIME_SECONDS:
            raise TokenRejected(RejectReason.LIFETIME_TOO_LONG, "token outlives 15 minutes")
        if identity.agent_id != declared_agent:
            raise TokenRejected(
                RejectReason.OTHER_AGENT,
                f"token of agent {identity.agent_id} presented for agent {declared_agent}",
            )
        if (
            identity.agent_id in self._suspended
            and not allow_suspended
            and identity.task_id not in self.exempt_tasks
        ):
            raise TokenRejected(RejectReason.SUSPENDED, f"agent {identity.agent_id} is suspended")
        return identity

    def suspend(self, agent_id: str) -> None:
        """Quarantine: every token of this agent is rejected until `resume`."""
        self._suspended.add(agent_id)
        self._notify()

    def resume(self, agent_id: str) -> None:
        self._suspended.discard(agent_id)
        self._notify()

    def _notify(self) -> None:
        if self.on_suspension_change is not None:
            self.on_suspension_change()

    def is_suspended(self, agent_id: str) -> bool:
        return agent_id in self._suspended

    def _decode(self, token: str) -> Mapping[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise TokenRejected(RejectReason.MALFORMED, str(exc)) from exc
        if header.get("alg") != ALGORITHM:
            raise TokenRejected(RejectReason.MALFORMED, f"algorithm {header.get('alg')!r}")
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                self._public,
                algorithms=[ALGORITHM],
                audience=self.audience,
                options={
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                    "require": _REQUIRED_CLAIMS,
                },
            )
        except jwt.InvalidAudienceError as exc:
            raise TokenRejected(RejectReason.WRONG_AUDIENCE, str(exc)) from exc
        except jwt.InvalidSignatureError as exc:
            raise TokenRejected(RejectReason.BAD_SIGNATURE, str(exc)) from exc
        except jwt.PyJWTError as exc:
            raise TokenRejected(RejectReason.MALFORMED, str(exc)) from exc
        if claims.get("aud") != self.audience:
            raise TokenRejected(RejectReason.WRONG_AUDIENCE, "audience is not exactly this gateway")
        return claims

    @staticmethod
    def _identity(claims: Mapping[str, Any]) -> tuple[AgentIdentity, int]:
        try:
            agent_id = _require_identifier("agent_id", claims.get("agent_id"))
            role = _require_identifier("role", claims.get("role"))
            task_raw = claims.get("task_id")
            task_id = None if task_raw is None else _require_identifier("task_id", task_raw)
            token_id = _require_identifier("jti", claims.get("jti"))
        except ValueError as exc:
            raise TokenRejected(RejectReason.MALFORMED, str(exc)) from exc
        issued_at, expires_at = claims.get("iat"), claims.get("exp")
        if not isinstance(issued_at, int) or not isinstance(expires_at, int):
            raise TokenRejected(RejectReason.MALFORMED, "iat and exp must be integers")
        mode = claims.get("mode")
        if mode not in (None, IMPLICIT_MODE) or (mode is not None and task_id is not None):
            raise TokenRejected(RejectReason.MALFORMED, "mode claim is not valid")
        identity = AgentIdentity(
            agent_id, role, task_id, token_id, expires_at, implicit=mode == IMPLICIT_MODE
        )
        return identity, issued_at
