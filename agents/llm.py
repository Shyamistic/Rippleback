"""The agents' only way to a model: the proxy, with the agent's own task token (W16, W18).

`AgentModel` turns the proxy's answers into three outcomes an agent can act on: a `Completion`, a
`ModelUnavailable` (cap used up, provider down, proxy unreachable: the caller falls back to its
scripted path), or `ModelOutputError` (the model answered but not in a usable form). It never sees
a provider credential; the proxy holds it. `PayloadReporter` tells the proxy what the gateway
delivered to the task, which is what the context-hygiene check compares prompts against.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from rippleback.llmproxy.client import ProxyClient
from rippleback.llmproxy.types import LimitReached, Refused

MIN_REPORTED_CHARS = 16
"""Strings shorter than this are not worth reporting: the proxy ignores them too."""


class ModelUnavailable(Exception):
    """The model cannot be used now. `kind` is `limit_reached` or the provider's error code."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message


class ModelOutputError(Exception):
    """The model answered, but the answer cannot be used (bad JSON, wrong tool, wrong shape)."""


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Completion:
    content: str | None
    tool_calls: tuple[ToolCall, ...]
    message: dict[str, Any]
    finish_reason: str


def task_token(context: object) -> str | None:
    """The task token of the context's gateway session, which is also the proxy credential.

    The runtime keeps it on the session's connection. The agent reaches no other service with it.
    """
    connection = getattr(getattr(context, "gateway", None), "_connection", None)
    token = getattr(connection, "bearer_token", None)
    return token if isinstance(token, str) and token else None


def string_leaves(value: object, minimum: int = MIN_REPORTED_CHARS) -> list[str]:
    """Every string of a JSON value that is long enough to compare."""
    found: list[str] = []
    if isinstance(value, str):
        if len(value) >= minimum:
            found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(string_leaves(item, minimum))
    elif isinstance(value, list | tuple):
        for item in value:
            found.extend(string_leaves(item, minimum))
    return found


class PayloadReporter:
    """Collects what the gateway handed to this task and reports it to the proxy in batches.

    A report is the agent's own account, recorded by the proxy under the token's task id only.
    """

    def __init__(self, client: ProxyClient | None) -> None:
        self._client = client
        self._pending: list[str] = []
        self.reported = 0

    def add(self, value: object) -> None:
        """Note a tool result, a document or a prompt that reached the task."""
        if self._client is None:
            return
        if isinstance(value, str):
            self._pending.append(value)
            return
        self._pending.append(json.dumps(value, sort_keys=True))
        self._pending.extend(string_leaves(value))

    async def flush(self) -> None:
        if self._client is None or not self._pending:
            return
        texts, self._pending = self._pending, []
        self.reported += await self._client.deliver(texts)


@dataclass(slots=True)
class AgentModel:
    """One task's handle on the model."""

    client: ProxyClient
    reporter: PayloadReporter | None = None
    max_tokens: int = 1500
    reasoning_effort: str = "low"
    calls: int = field(default=0)

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> Completion:
        if self.reporter is not None:
            await self.reporter.flush()  # the proxy must know what the task was given first
        body: dict[str, Any] = {
            "messages": messages,
            "temperature": 0,
            "max_completion_tokens": max_tokens or self.max_tokens,
            "reasoning_effort": self.reasoning_effort,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice or "auto"
        self.calls += 1
        result = await self.client.chat(body)
        if isinstance(result, LimitReached):
            raise ModelUnavailable("limit_reached", result.message)
        if isinstance(result, Refused):
            raise ModelUnavailable(result.code, result.message)
        return parse_completion(result)

    async def aclose(self) -> None:
        await self.client.aclose()


def parse_completion(data: dict[str, Any]) -> Completion:
    try:
        choice = data["choices"][0]
        message = dict(choice["message"])
    except (KeyError, IndexError, TypeError) as error:
        raise ModelOutputError("the model answer has no message") from error
    calls: list[ToolCall] = []
    for raw in message.get("tool_calls") or []:
        try:
            function = raw["function"]
            arguments = json.loads(function.get("arguments") or "{}")
            name = str(function["name"])
        except (KeyError, TypeError, ValueError) as error:
            raise ModelOutputError("a tool call is not valid JSON") from error
        if not isinstance(arguments, dict):
            raise ModelOutputError("tool call arguments are not an object")
        calls.append(ToolCall(str(raw.get("id", "")), name, arguments))
    content = message.get("content")
    return Completion(
        content if isinstance(content, str) else None,
        tuple(calls),
        message,
        str(choice.get("finish_reason", "")),
    )
