"""The provider interface and the fake provider used by tests and the Docker rehearsal (W18).

A provider takes the effective chat-completions body and returns a `ProviderReply` in
chat-completion shape or raises `ProviderError`. `FakeProvider` answers deterministically from the
request, so two proxies given the same request produce the same bytes, and it never opens a socket.

Directives in the last message let a test script the answer without a model:
`[[call:NAME {"json": "args"}]]` answers with a tool call and `[[fail:KIND]]` raises that
`ProviderError` kind (`rate_limited`, `unavailable`, `timeout`, `access_denied`).
"""

from __future__ import annotations

import json
import re
from typing import Any, Final, Protocol

from .types import ProviderError, ProviderReply, canonical, estimate_tokens, sha256_hex

FAIL_STATUS: Final = {
    "rate_limited": 429,
    "unavailable": 503,
    "timeout": 504,
    "access_denied": 502,
    "invalid_request": 400,
}
_CALL: Final = re.compile(r"\[\[call:([A-Za-z0-9_.-]+)\s*(\{.*?\})?\]\]", re.DOTALL)
_FAIL: Final = re.compile(r"\[\[fail:([a-z_]+)\]\]")


class Provider(Protocol):
    async def complete(self, body: dict[str, Any]) -> ProviderReply: ...

    async def aclose(self) -> None: ...


def completion(
    *,
    ident: str,
    model: str,
    content: str | None,
    tool_calls: list[dict[str, Any]] | None,
    finish_reason: str,
    input_tokens: int,
    output_tokens: int,
    created: int = 1_700_000_000,
) -> dict[str, Any]:
    """A chat-completion object in the one shape the proxy returns."""
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": ident,
        "object": "chat.completion",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": {
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    }


class FakeProvider:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        self.calls.append(body)
        digest = sha256_hex(canonical(body))
        text = _last_text(body)
        failure = _FAIL.search(text)
        if failure is not None:
            kind = failure.group(1)
            raise ProviderError(kind, FAIL_STATUS.get(kind, 502), f"scripted failure: {kind}")
        input_tokens = estimate_tokens(canonical(body.get("messages", [])).decode("utf-8"))
        call = _CALL.search(text)
        if call is not None:
            arguments = json.dumps(json.loads(call.group(2) or "{}"), sort_keys=True)
            tool_call = {
                "id": f"call_{digest[:10]}",
                "type": "function",
                "function": {"name": call.group(1), "arguments": arguments},
            }
            output_tokens = estimate_tokens(arguments)
            response = completion(
                ident=f"chatcmpl-fake-{digest[:12]}",
                model=str(body.get("model")),
                content=None,
                tool_calls=[tool_call],
                finish_reason="tool_calls",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        else:
            content = f"fake-reply:{digest[:12]}"
            output_tokens = estimate_tokens(content)
            response = completion(
                ident=f"chatcmpl-fake-{digest[:12]}",
                model=str(body.get("model")),
                content=content,
                tool_calls=None,
                finish_reason="stop",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        return ProviderReply(response, input_tokens, output_tokens)

    async def aclose(self) -> None:
        return None


def _last_text(body: dict[str, Any]) -> str:
    messages = body.get("messages") or []
    content = messages[-1].get("content") if messages else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return ""
