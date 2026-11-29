"""The Bedrock adapter for `openai.gpt-oss-20b-1:0` (W18).

It speaks the documented OpenAI Chat Completions endpoint of Bedrock Runtime,
`POST {endpoint}/openai/v1/chat/completions`, authenticated with an Amazon Bedrock API key as a
bearer token (docs.aws.amazon.com/bedrock/latest/userguide/model-parameters-openai.html). The tier
is `service_tier`: `default` is Standard, `flex` is Flex (service-tiers-inference.html).

The mapping is three pure functions, tested on request and response fixtures that were built from
the documented format, not recorded from a live call (no model access was enabled when this was
written):

- `to_bedrock_request`: the agent's effective body to the provider body.
- `from_bedrock_response`: a provider chat-completion object to the proxy's response shape.
- `error_from_response`: an HTTP failure to a `ProviderError` that never echoes the credential.

Streaming is not used. Reasoning text is dropped from the answer, and its tokens still count in
`completion_tokens`, which is what Bedrock bills.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Final

import httpx2

from .config import ProxyConfig
from .providers import completion
from .types import ProviderError, ProviderReply, estimate_tokens

_REASONING: Final = re.compile(r"^\s*<reasoning>.*?</reasoning>\s*", re.DOTALL)
_FINISH: Final = {
    "stop": "stop",
    "end_turn": "stop",
    "length": "length",
    "max_tokens": "length",
    "tool_calls": "tool_calls",
    "tool_use": "tool_calls",
    "content_filter": "content_filter",
}
_ERROR_KIND: Final = {
    "ThrottlingException": ("rate_limited", 429),
    "ServiceQuotaExceededException": ("rate_limited", 429),
    "TooManyRequestsException": ("rate_limited", 429),
    "ModelTimeoutException": ("timeout", 504),
    "ModelNotReadyException": ("unavailable", 503),
    "ServiceUnavailableException": ("unavailable", 503),
    "InternalServerException": ("unavailable", 503),
    "AccessDeniedException": ("access_denied", 502),
    "UnrecognizedClientException": ("access_denied", 502),
    "ResourceNotFoundException": ("model_unavailable", 502),
    "ValidationException": ("invalid_request", 400),
}
_BY_STATUS: Final = {
    400: ("invalid_request", 400),
    401: ("access_denied", 502),
    403: ("access_denied", 502),
    404: ("model_unavailable", 502),
    408: ("timeout", 504),
    424: ("unavailable", 503),
    429: ("rate_limited", 429),
}
_SAFE: Final = {
    "access_denied": "the provider rejected the proxy's credentials or model access",
    "model_unavailable": "the provider does not serve the configured model to this account",
}


def to_bedrock_request(body: Mapping[str, Any], *, model: str, tier: str) -> dict[str, Any]:
    """Map the effective body to the provider body.

    `max_tokens` becomes `max_completion_tokens`, the name the Bedrock page documents. The model
    and the tier come from configuration only, so an agent cannot pick a dearer tier.
    """
    out = {k: v for k, v in body.items() if k not in {"max_tokens", "service_tier", "stream", "n"}}
    if "max_tokens" in body and "max_completion_tokens" not in body:
        out["max_completion_tokens"] = body["max_tokens"]
    out["model"] = model
    out["service_tier"] = tier
    return out


def from_bedrock_response(data: object, *, model: str, request_estimate: int) -> ProviderReply:
    """Map a provider chat-completion object to the proxy's response shape."""
    if not isinstance(data, dict):
        raise ProviderError("bad_response", 502, "the provider answer is not a JSON object")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderError("bad_response", 502, "the provider answer has no choices")
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ProviderError("bad_response", 502, "the provider answer has no message")
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            str(p.get("text", ""))
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    if content is not None and not isinstance(content, str):
        raise ProviderError("bad_response", 502, "the provider message content is not text")
    if content is not None:
        content = _REASONING.sub("", content)
    tool_calls = _tool_calls(message.get("tool_calls"))
    finish = _FINISH.get(str(choice.get("finish_reason")))
    if finish is None:
        raise ProviderError("bad_response", 502, "the provider finish_reason is unknown")
    if content is None and not tool_calls:
        content = ""
    usage = data.get("usage")
    prompt_tokens = _count(usage, "prompt_tokens")
    completion_tokens = _count(usage, "completion_tokens")
    if prompt_tokens is None or completion_tokens is None:
        # Unmetered output must not be free: fall back to the same high estimate used to reserve.
        prompt_tokens = request_estimate
        completion_tokens = estimate_tokens(json.dumps([content, tool_calls]))
    ident = data.get("id")
    created = data.get("created")
    response = completion(
        ident=ident if isinstance(ident, str) and ident else "chatcmpl-unknown",
        model=model,
        content=content,
        tool_calls=tool_calls,
        finish_reason=finish,
        input_tokens=prompt_tokens,
        output_tokens=completion_tokens,
        created=created if isinstance(created, int) and not isinstance(created, bool) else 0,
    )
    return ProviderReply(response, prompt_tokens, completion_tokens)


def _count(usage: object, name: str) -> int | None:
    value = usage.get(name) if isinstance(usage, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _tool_calls(raw: object) -> list[dict[str, Any]]:
    if raw in (None, []):
        return []
    if not isinstance(raw, list):
        raise ProviderError("bad_response", 502, "tool_calls is not a list")
    calls: list[dict[str, Any]] = []
    for item in raw:
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            raise ProviderError("bad_response", 502, "a tool call has no function name")
        arguments = function.get("arguments", "{}")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
        ident = item.get("id")
        calls.append(
            {
                "id": ident if isinstance(ident, str) and ident else f"call_{len(calls)}",
                "type": "function",
                "function": {"name": function["name"], "arguments": arguments},
            }
        )
    return calls


def error_from_response(
    status: int, headers: Mapping[str, str], data: object, *, secret: str | None
) -> ProviderError:
    """Map a failed provider response to a `ProviderError`, scrubbing the credential."""
    named = headers.get("x-amzn-errortype", "").split(":")[0]
    kind, out_status = _ERROR_KIND.get(named) or _BY_STATUS.get(status) or ("unavailable", 503)
    text = _SAFE.get(kind) or _provider_message(data) or f"the provider answered HTTP {status}"
    if secret:
        text = text.replace(secret, "[redacted]")
    return ProviderError(kind, out_status, text[:300])


def _provider_message(data: object) -> str:
    if isinstance(data, dict):
        inner = data.get("error")
        if isinstance(inner, dict):
            data = inner
        message = data.get("message")
        if isinstance(message, str):
            return " ".join(message.split())
    return ""


class BedrockProvider:
    def __init__(self, config: ProxyConfig, client: httpx2.AsyncClient | None = None) -> None:
        self._config = config
        self._client = client or httpx2.AsyncClient(timeout=httpx2.Timeout(config.timeout_s))

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        config = self._config
        request = to_bedrock_request(body, model=config.model, tier=config.service_tier)
        try:
            response = await self._client.post(
                f"{config.endpoint_url}/openai/v1/chat/completions",
                json=request,
                headers={"authorization": f"Bearer {config.api_key}"},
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
        return from_bedrock_response(data, model=config.model, request_estimate=estimate)

    async def aclose(self) -> None:
        await self._client.aclose()
