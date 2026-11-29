"""W18: the Bedrock adapter's request and response mapping, on constructed fixtures only.

No test here opens a network connection or needs an AWS credential. The HTTP layer is
`httpx2.MockTransport`, so the adapter's real code path (URL, headers, body, status handling) runs
against the fixture answers.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from rippleback.llmproxy import BedrockProvider, ProviderError, ProxyConfig
from rippleback.llmproxy.bedrock import (
    error_from_response,
    from_bedrock_response,
    to_bedrock_request,
)
from rippleback.llmproxy.types import ChatRequest, canonical

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "bedrock_cases.json").read_text(encoding="utf-8")
)
MODEL = FIXTURES["model"]
KEY = "TEST-KEY-NOT-REAL"
CASES = FIXTURES["cases"]
ERRORS = FIXTURES["errors"]


def config(**changes: Any) -> ProxyConfig:
    values: dict[str, Any] = {
        "provider": "bedrock",
        "api_key": KEY,
        "endpoint": "https://bedrock-runtime.us-east-1.amazonaws.com",
    }
    values.update(changes)
    return ProxyConfig(**values)


def provider_for(handler: Any, **changes: Any) -> BedrockProvider:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return BedrockProvider(config(**changes), client)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_request_mapping_matches_the_documented_body(case: dict[str, Any]) -> None:
    effective = ChatRequest.parse(case["agent_request"], model=MODEL).body
    mapped = to_bedrock_request(effective, model=MODEL, tier="default")
    assert mapped == case["provider_request"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_response_mapping_gives_the_proxy_shape(case: dict[str, Any]) -> None:
    reply = from_bedrock_response(
        case["provider_response"]["body"], model=MODEL, request_estimate=1
    )
    want = case["expected"]
    choice = reply.response["choices"][0]
    assert choice["message"] == want["message"]
    assert choice["finish_reason"] == want["finish_reason"]
    assert (reply.input_tokens, reply.output_tokens) == (
        want["input_tokens"],
        want["output_tokens"],
    )
    assert reply.response["usage"]["total_tokens"] == want["input_tokens"] + want["output_tokens"]
    assert reply.response["model"] == MODEL
    canonical(reply.response)  # the cache stores canonical bytes, so the mapping must be JSON


def test_the_agent_cannot_choose_the_tier_or_the_model() -> None:
    body = ChatRequest.parse(
        {"model": "other", "messages": [{"role": "user", "content": "hi"}]}, model=MODEL
    ).body
    assert body["model"] == MODEL
    assert to_bedrock_request(body, model=MODEL, tier="flex")["service_tier"] == "flex"
    with pytest.raises(Exception, match="unsupported fields: service_tier"):
        ChatRequest.parse(
            {"messages": [{"role": "user", "content": "hi"}], "service_tier": "priority"},
            model=MODEL,
        )


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_adapter_posts_to_the_chat_completions_endpoint_with_the_bearer_key(
    case: dict[str, Any],
) -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            case["provider_response"]["status"],
            json=case["provider_response"]["body"],
            headers=case["provider_response"]["headers"],
        )

    body = ChatRequest.parse(case["agent_request"], model=MODEL).body
    reply = asyncio.run(provider_for(handler).complete(body))
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == (
        "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1/chat/completions"
    )
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content) == case["provider_request"]
    assert reply.response["choices"][0]["message"] == case["expected"]["message"]


def test_flex_tier_is_a_configuration_choice() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json=CASES[0]["provider_response"]["body"])

    body = ChatRequest.parse(CASES[0]["agent_request"], model=MODEL).body
    asyncio.run(provider_for(handler, service_tier="flex").complete(body))
    assert seen[0]["service_tier"] == "flex"


def test_missing_usage_falls_back_to_a_high_estimate_so_output_is_never_free() -> None:
    data = json.loads(json.dumps(CASES[0]["provider_response"]["body"]))
    del data["usage"]
    reply = from_bedrock_response(data, model=MODEL, request_estimate=77)
    assert reply.input_tokens == 77
    assert reply.output_tokens >= 1


@pytest.mark.parametrize(
    "data",
    [None, [], {}, {"choices": []}, {"choices": [{"message": 3}]}],
    ids=["none", "list", "empty", "no-choices", "bad-message"],
)
def test_malformed_answers_become_a_provider_error(data: object) -> None:
    with pytest.raises(ProviderError) as caught:
        from_bedrock_response(data, model=MODEL, request_estimate=1)
    assert caught.value.kind == "bad_response"
    assert caught.value.status == 502


def test_an_unknown_finish_reason_and_a_nameless_tool_call_are_refused() -> None:
    base = json.loads(json.dumps(CASES[1]["provider_response"]["body"]))
    base["choices"][0]["finish_reason"] = "mystery"
    with pytest.raises(ProviderError):
        from_bedrock_response(base, model=MODEL, request_estimate=1)
    base["choices"][0]["finish_reason"] = "tool_calls"
    base["choices"][0]["message"]["tool_calls"] = [{"id": "x", "function": {}}]
    with pytest.raises(ProviderError):
        from_bedrock_response(base, model=MODEL, request_estimate=1)


@pytest.mark.parametrize("case", ERRORS, ids=[c["name"] for c in ERRORS])
def test_provider_errors_map_to_stable_kinds_and_never_echo_the_key(case: dict[str, Any]) -> None:
    error = error_from_response(case["status"], case["headers"], case["body"], secret=KEY)
    assert (error.kind, error.status) == (case["kind"], case["out_status"])
    assert KEY not in error.message
    assert KEY not in str(error)


@pytest.mark.parametrize("case", ERRORS, ids=[c["name"] for c in ERRORS])
def test_the_adapter_raises_on_every_error_response(case: dict[str, Any]) -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(case["status"], json=case["body"], headers=case["headers"])

    body = ChatRequest.parse(CASES[0]["agent_request"], model=MODEL).body
    with pytest.raises(ProviderError) as caught:
        asyncio.run(provider_for(handler).complete(body))
    assert caught.value.kind == case["kind"]
    assert KEY not in caught.value.message


def test_a_non_json_error_body_and_transport_failures_are_handled() -> None:
    body = ChatRequest.parse(CASES[0]["agent_request"], model=MODEL).body

    def html(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(502, content=b"<html>bad gateway</html>")

    with pytest.raises(ProviderError) as caught:
        asyncio.run(provider_for(html).complete(body))
    assert caught.value.kind == "unavailable"

    def refuse(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route")

    with pytest.raises(ProviderError) as caught:
        asyncio.run(provider_for(refuse).complete(body))
    assert (caught.value.kind, caught.value.status) == ("unavailable", 503)

    def slow(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow")

    with pytest.raises(ProviderError) as caught:
        asyncio.run(provider_for(slow).complete(body))
    assert (caught.value.kind, caught.value.status) == ("timeout", 504)
