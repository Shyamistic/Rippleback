"""Request, response and error types of the LLM proxy (W18).

A request is the OpenAI chat-completions body the agent sent, checked against an allow-list and
rewritten to the one model the proxy is configured for. Its cache key is the SHA-256 of the RFC 8785
canonical form of that effective body, so two requests that mean the same thing share a key and a
replay returns the same bytes.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, cast

import rfc8785

ROLES: Final = frozenset({"system", "developer", "user", "assistant", "tool"})
ALLOWED_FIELDS: Final = frozenset(
    {
        "model",
        "messages",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "stop",
        "seed",
        "reasoning_effort",
        "response_format",
        "stream",
        "n",
    }
)


def canonical(value: object) -> bytes:
    """RFC 8785 canonical JSON, the form every hash and cached body is taken from."""
    return rfc8785.dumps(cast("Any", value))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def estimate_tokens(text: str) -> int:
    """A deliberately high token estimate (three characters a token) used to reserve spend."""
    return max(1, math.ceil(len(text) / 3))


class RequestError(ValueError):
    """The agent's request is not one the proxy accepts. `code` is the OpenAI-style error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ProviderError(Exception):
    """The provider could not answer. `kind` is a stable name; `status` is what the caller sees.

    `message` never carries the provider's credential: providers scrub it before raising.
    """

    def __init__(self, kind: str, status: int, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.status = status
        self.message = message


@dataclass(frozen=True, slots=True)
class Caller:
    """Who is asking, from a verified task token."""

    agent_id: str
    task_id: str
    role: str


@dataclass(frozen=True, slots=True)
class ProviderReply:
    """A provider answer already in chat-completion shape, with the tokens it reports."""

    response: dict[str, Any]
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class ChatRequest:
    """A validated request whose `model` is the configured one."""

    body: dict[str, Any]

    @classmethod
    def parse(cls, raw: object, *, model: str) -> ChatRequest:
        if not isinstance(raw, Mapping):
            raise RequestError("invalid_request", "the request body must be a JSON object")
        unknown = sorted(set(raw) - ALLOWED_FIELDS)
        if unknown:
            raise RequestError("invalid_request", f"unsupported fields: {', '.join(unknown)}")
        if raw.get("stream"):
            raise RequestError("invalid_request", "streaming is not supported by the proxy")
        if raw.get("n", 1) != 1:
            raise RequestError("invalid_request", "only n=1 is supported")
        messages = raw.get("messages")
        if not isinstance(messages, list) or not messages:
            raise RequestError("invalid_request", "messages must be a non-empty list")
        for message in messages:
            if not isinstance(message, Mapping) or message.get("role") not in ROLES:
                raise RequestError("invalid_request", "every message needs a known role")
        body = {k: v for k, v in raw.items() if k not in {"stream", "n"}}
        body["model"] = model
        try:
            json.dumps(body)
            canonical(body)
        except (TypeError, ValueError) as error:
            raise RequestError("invalid_request", "the request is not canonical JSON") from error
        return cls(body)

    @property
    def messages(self) -> list[dict[str, Any]]:
        return list(self.body["messages"])

    @property
    def key(self) -> str:
        return sha256_hex(canonical(self.body))

    def input_estimate(self) -> int:
        return estimate_tokens(canonical(self.body).decode("utf-8"))

    def output_limit(self, default: int) -> int:
        for name in ("max_completion_tokens", "max_tokens"):
            value = self.body.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                return value
        return default


@dataclass(frozen=True, slots=True)
class Completed:
    """A served request. `body` is the exact bytes returned, and a replay returns the same bytes."""

    body: bytes
    cache_hit: bool
    request_key: str
    response_key: str
    input_tokens: int
    output_tokens: int
    cost_nano: int


@dataclass(frozen=True, slots=True)
class LimitReached:
    """The global spend cap does not allow the call. `message` is plain text for any caller."""

    message: str
    cap_minor: int
    spent_minor: int
    currency: str

    def error_body(self) -> dict[str, Any]:
        return {
            "error": {
                "type": "limit_reached",
                "code": "limit_reached",
                "message": self.message,
                "cap_minor": self.cap_minor,
                "spent_minor": self.spent_minor,
                "currency": self.currency,
            }
        }


@dataclass(frozen=True, slots=True)
class Refused:
    """The proxy refused the request or the provider failed. Nothing was spent."""

    status: int
    code: str
    message: str

    def error_body(self) -> dict[str, Any]:
        return {"error": {"type": self.code, "code": self.code, "message": self.message}}
