"""The Bedrock Converse adapter, for the Amazon Nova models (W16, decision of 1 Dec).

The account cannot use `openai.gpt-oss-20b`, so the finale model is `global.amazon.nova-2-lite-v1:0`
in ap-south-1, with `apac.amazon.nova-lite-v1:0` behind it. Both are reached through the Converse
API, `POST {endpoint}/model/{modelId}/converse`, with an Amazon Bedrock API key as a bearer token.
The agent still speaks the OpenAI chat-completions shape to the proxy; this module maps it.

Three pure functions, tested on request and response fixtures built from the Converse documentation
(not recorded from a live call):
- `to_converse_request`: system and developer messages become `system`; an assistant's tool calls
  become `toolUse` blocks; tool messages become `toolResult` blocks of one user turn; `tools`
  become `toolConfig`. Converse needs alternating roles, so neighbouring turns of one role merge.
- `from_converse_response`: text and `toolUse` blocks back to a chat completion, `stopReason` to
  `finish_reason`, `usage` to token counts.
- the error mapping is `bedrock.error_from_response`, shared with the gpt-oss adapter.

`ConverseProvider` tries the configured model, then `fallback_model` when the first cannot answer
(not served to the account, access denied, unavailable, timed out, throttled). Another failure
(a request the model rejects) is not retried: a second model would reject it too.
"""

from __future__ import annotations

import json
from typing import Any, Final
from urllib.parse import quote

import httpx2

from .bedrock import error_from_response
from .config import ProxyConfig
from .providers import completion
from .types import ProviderError, ProviderReply, estimate_tokens, sha256_hex

_STOP: Final = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "content_filtered": "content_filter",
    "guardrail_intervened": "content_filter",
}
FALLBACK_KINDS: Final = frozenset(
    {"model_unavailable", "access_denied", "unavailable", "timeout", "rate_limited"}
)


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type", "text") == "text"
        )
    return ""


def _tool_input(arguments: object) -> dict[str, Any]:
    if isinstance(arguments, dict):
        return arguments
    try:
        decoded = json.loads(arguments) if isinstance(arguments, str) and arguments else {}
    except ValueError:
        decoded = {}
    return decoded if isinstance(decoded, dict) else {}


def _append(turns: list[dict[str, Any]], role: str, blocks: list[dict[str, Any]]) -> None:
    if not blocks:
        return
    if turns and turns[-1]["role"] == role:
        turns[-1]["content"].extend(blocks)
    else:
        turns.append({"role": role, "content": list(blocks)})


def to_converse_request(body: dict[str, Any]) -> dict[str, Any]:
    """Map the effective chat-completions body to a Converse request."""
    system: list[dict[str, Any]] = []
    turns: list[dict[str, Any]] = []
    for message in body.get("messages", []):
        role, content = message.get("role"), message.get("content")
        if role in ("system", "developer"):
            if _text(content):
                system.append({"text": _text(content)})
        elif role == "tool":
            result = {
                "toolUseId": str(message.get("tool_call_id", "")),
                "content": [{"text": _text(content) or "(no output)"}],
            }
            _append(turns, "user", [{"toolResult": result}])
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            if _text(content):
                blocks.append({"text": _text(content)})
            for call in message.get("tool_calls") or []:
                function = call.get("function", {})
                blocks.append(
                    {
                        "toolUse": {
                            "toolUseId": str(call.get("id", "")),
                            "name": str(function.get("name", "")),
                            "input": _tool_input(function.get("arguments")),
                        }
                    }
                )
            _append(turns, "assistant", blocks)
        else:
            _append(turns, "user", [{"text": _text(content) or "(empty)"}])
    request: dict[str, Any] = {"messages": turns}
    if system:
        request["system"] = system
    inference: dict[str, Any] = {}
    limit = body.get("max_completion_tokens", body.get("max_tokens"))
    if isinstance(limit, int) and not isinstance(limit, bool):
        inference["maxTokens"] = limit
    if isinstance(body.get("temperature"), int | float):
        inference["temperature"] = body["temperature"]
    if isinstance(body.get("top_p"), int | float):
        inference["topP"] = body["top_p"]
    stop = body.get("stop")
    if isinstance(stop, str):
        stop = [stop]
    if isinstance(stop, list) and stop:
        inference["stopSequences"] = [str(s) for s in stop]
    if inference:
        request["inferenceConfig"] = inference
    tools = body.get("tools")
    choice = body.get("tool_choice")
    if isinstance(tools, list) and tools and choice != "none":
        specs = []
        for tool in tools:
            function = tool.get("function", {})
            spec: dict[str, Any] = {
                "name": str(function.get("name", "")),
                "inputSchema": {"json": function.get("parameters") or {"type": "object"}},
            }
            if function.get("description"):
                spec["description"] = str(function["description"])
            specs.append({"toolSpec": spec})
        config: dict[str, Any] = {"tools": specs}
        if choice == "required":
            config["toolChoice"] = {"any": {}}
        elif isinstance(choice, dict) and isinstance(choice.get("function"), dict):
            config["toolChoice"] = {"tool": {"name": str(choice["function"].get("name", ""))}}
        request["toolConfig"] = config
    return request


def from_converse_response(data: object, *, model: str, request_estimate: int) -> ProviderReply:
    """Map a Converse answer to the proxy's chat-completion response."""
    if not isinstance(data, dict):
        raise ProviderError("bad_response", 502, "the provider answer is not a JSON object")
    output = data.get("output")
    message = output.get("message") if isinstance(output, dict) else None
    blocks = message.get("content") if isinstance(message, dict) else None
    if not isinstance(blocks, list):
        raise ProviderError("bad_response", 502, "the provider answer has no message content")
    texts: list[str] = []
    calls: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if isinstance(block.get("text"), str):
            texts.append(block["text"])
        elif isinstance(block.get("toolUse"), dict):
            use = block["toolUse"]
            if not isinstance(use.get("name"), str):
                raise ProviderError("bad_response", 502, "a tool use has no name")
            calls.append(
                {
                    "id": str(use.get("toolUseId") or f"call_{len(calls)}"),
                    "type": "function",
                    "function": {
                        "name": use["name"],
                        "arguments": json.dumps(use.get("input") or {}, sort_keys=True),
                    },
                }
            )
    finish = _STOP.get(str(data.get("stopReason")))
    if finish is None:
        raise ProviderError("bad_response", 502, "the provider stopReason is unknown")
    content = "".join(texts) if texts else (None if calls else "")
    usage = data.get("usage")
    given_in = usage.get("inputTokens") if isinstance(usage, dict) else None
    given_out = usage.get("outputTokens") if isinstance(usage, dict) else None
    if not all(
        isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (given_in, given_out)
    ):
        # Unmetered output must not be free: fall back to the high estimate used to reserve.
        given_in = request_estimate
        given_out = estimate_tokens(json.dumps([content, calls]))
    assert isinstance(given_in, int) and isinstance(given_out, int)
    response = completion(
        ident=f"chatcmpl-converse-{sha256_hex(json.dumps([content, calls]).encode())[:12]}",
        model=model,
        content=content,
        tool_calls=calls,
        finish_reason=finish,
        input_tokens=given_in,
        output_tokens=given_out,
    )
    return ProviderReply(response, given_in, given_out)


class ConverseProvider:
    def __init__(self, config: ProxyConfig, client: httpx2.AsyncClient | None = None) -> None:
        self._config = config
        self._client = client or httpx2.AsyncClient(timeout=httpx2.Timeout(config.timeout_s))
        self.used: list[str] = []
        """The model that answered each call, newest last (for the report)."""

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        models = [self._config.model]
        if self._config.fallback_model and self._config.fallback_model != self._config.model:
            models.append(self._config.fallback_model)
        request = to_converse_request(body)
        failure: ProviderError | None = None
        for model in models:
            try:
                reply = await self._call(model, request)
            except ProviderError as error:
                failure = error
                if error.kind not in FALLBACK_KINDS:
                    raise
                continue
            self.used.append(model)
            return reply
        assert failure is not None
        raise failure

    async def _call(self, model: str, request: dict[str, Any]) -> ProviderReply:
        config = self._config
        url = f"{config.endpoint_url}/model/{quote(model, safe='')}/converse"
        try:
            response = await self._client.post(
                url, json=request, headers={"authorization": f"Bearer {config.api_key}"}
            )
        except httpx2.TimeoutException as error:
            raise ProviderError("timeout", 504, "the provider did not answer in time") from error
        except httpx2.HTTPError as error:
            raise ProviderError("unavailable", 503, "the provider could not be reached") from error
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code != 200:
            raise error_from_response(
                response.status_code, response.headers, data, secret=config.api_key
            )
        estimate = estimate_tokens(json.dumps(request.get("messages", [])))
        return from_converse_response(data, model=model, request_estimate=estimate)

    async def aclose(self) -> None:
        await self._client.aclose()
