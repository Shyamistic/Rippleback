"""Agent tokens: issue, verify, and every rejection reason the boundary panel shows."""

from __future__ import annotations

import base64

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.gateway._fakes import ManualClock
from rippleback.gateway.sources import IdSource, epoch_seconds
from rippleback.gateway.tokens import (
    MAX_LIFETIME_SECONDS,
    RejectReason,
    TokenRejected,
    TokenService,
    load_signing_key,
)

AUDIENCE = "rb-gw-test"


def service(
    clock: ManualClock, key: Ed25519PrivateKey | None = None, audience: str = AUDIENCE
) -> TokenService:
    return TokenService(
        audience=audience,
        signing_key=key or Ed25519PrivateKey.from_private_bytes(bytes(range(32))),
        clock=clock,
        ids=IdSource(1),
    )


def rejected(svc: TokenService, token: str | None, agent: str) -> TokenRejected:
    with pytest.raises(TokenRejected) as info:
        svc.verify(token, declared_agent=agent)
    return info.value


def test_issue_and_verify_round_trip() -> None:
    clock = ManualClock()
    svc = service(clock)
    issued = svc.issue("matcher-1", "matcher", task_id="t-1", ttl_seconds=600)
    identity = svc.verify(issued.token, declared_agent="matcher-1")
    assert identity == issued.identity
    assert identity.task_id == "t-1"
    assert identity.expires_at == epoch_seconds(clock.now()) + 600
    claims = jwt.decode(issued.token, options={"verify_signature": False})
    assert claims["aud"] == AUDIENCE
    assert claims["agent_id"] == "matcher-1"
    assert claims["role"] == "matcher"
    assert jwt.get_unverified_header(issued.token)["alg"] == "EdDSA"


def test_expired_token_is_rejected() -> None:
    clock = ManualClock()
    svc = service(clock)
    token = svc.issue("matcher-1", "matcher", ttl_seconds=60).token
    clock.advance(60)
    error = rejected(svc, token, "matcher-1")
    assert error.reason is RejectReason.EXPIRED
    assert error.http_status == 401


def test_wrong_audience_is_rejected() -> None:
    clock = ManualClock()
    key = Ed25519PrivateKey.generate()
    other_gateway = service(clock, key, audience="rb-gw-other")
    token = other_gateway.issue("matcher-1", "matcher").token
    assert rejected(service(clock, key), token, "matcher-1").reason is RejectReason.WRONG_AUDIENCE


def test_other_agents_token_is_rejected() -> None:
    clock = ManualClock()
    svc = service(clock)
    stolen = svc.issue("payments-1", "payments").token
    error = rejected(svc, stolen, "matcher-1")
    assert error.reason is RejectReason.OTHER_AGENT
    assert error.http_status == 403
    assert "payments-1" in error.detail


def test_token_signed_by_another_key_is_rejected() -> None:
    clock = ManualClock()
    forged = service(clock, Ed25519PrivateKey.generate()).issue("matcher-1", "matcher").token
    assert rejected(service(clock), forged, "matcher-1").reason is RejectReason.BAD_SIGNATURE


def test_tampered_claims_break_the_signature() -> None:
    clock = ManualClock()
    svc = service(clock)
    header, _, signature = svc.issue("matcher-1", "matcher").token.split(".")
    other = svc.issue("matcher-1", "admin").token.split(".")[1]
    assert rejected(svc, f"{header}.{other}x.{signature}", "matcher-1").reason in {
        RejectReason.BAD_SIGNATURE,
        RejectReason.MALFORMED,
    }
    assert rejected(svc, f"{header}.{other}.{signature}", "matcher-1").reason is (
        RejectReason.BAD_SIGNATURE
    )


@pytest.mark.parametrize("token", [None, "", "abc", "a.b.c"])
def test_missing_or_garbled_tokens_are_rejected(token: str | None) -> None:
    error = rejected(service(ManualClock()), token, "matcher-1")
    expected = RejectReason.MISSING if not token else RejectReason.MALFORMED
    assert error.reason is expected


def test_unsigned_and_symmetric_tokens_are_rejected() -> None:
    clock = ManualClock()
    now = epoch_seconds(clock.now())
    claims = {
        "aud": AUDIENCE,
        "agent_id": "matcher-1",
        "role": "matcher",
        "iat": now,
        "exp": now + 60,
        "jti": "tok-x",
    }
    for token in (
        jwt.encode(claims, None, algorithm="none"),
        jwt.encode(claims, "s" * 32, algorithm="HS256"),
    ):
        assert rejected(service(clock), token, "matcher-1").reason is RejectReason.MALFORMED


def test_lifetime_longer_than_fifteen_minutes_is_rejected() -> None:
    clock = ManualClock()
    key = Ed25519PrivateKey.generate()
    now = epoch_seconds(clock.now())
    claims = {
        "aud": AUDIENCE,
        "agent_id": "matcher-1",
        "role": "matcher",
        "iat": now,
        "exp": now + MAX_LIFETIME_SECONDS + 1,
        "jti": "tok-long",
    }
    token = jwt.encode(claims, key, algorithm="EdDSA")
    error = rejected(service(clock, key), token, "matcher-1")
    assert error.reason is RejectReason.LIFETIME_TOO_LONG
    with pytest.raises(ValueError):
        service(clock).issue("matcher-1", "matcher", ttl_seconds=MAX_LIFETIME_SECONDS + 1)


def test_cached_tokens_are_still_checked_for_expiry_and_agent() -> None:
    clock = ManualClock()
    svc = service(clock)
    token = svc.issue("matcher-1", "matcher", ttl_seconds=60).token
    assert svc.verify(token, declared_agent="matcher-1").agent_id == "matcher-1"
    assert rejected(svc, token, "payments-1").reason is RejectReason.OTHER_AGENT
    clock.advance(61)
    assert rejected(svc, token, "matcher-1").reason is RejectReason.EXPIRED


def test_suspended_agent_is_rejected_until_resumed() -> None:
    svc = service(ManualClock())
    token = svc.issue("matcher-1", "matcher").token
    svc.suspend("matcher-1")
    assert rejected(svc, token, "matcher-1").reason is RejectReason.SUSPENDED
    svc.resume("matcher-1")
    assert svc.verify(token, declared_agent="matcher-1").agent_id == "matcher-1"


def test_issue_validates_identifiers() -> None:
    svc = service(ManualClock())
    with pytest.raises(ValueError):
        svc.issue("matcher#1", "matcher")
    with pytest.raises(ValueError):
        svc.issue("matcher-1", "matcher", task_id="task with spaces")


def test_load_signing_key() -> None:
    seed = bytes(range(32))
    key, generated = load_signing_key(base64.urlsafe_b64encode(seed).decode().rstrip("="))
    assert not generated
    assert key.private_bytes_raw() == seed
    _, generated = load_signing_key(None)
    assert generated
    with pytest.raises(ValueError):
        load_signing_key(base64.b64encode(b"short").decode())
