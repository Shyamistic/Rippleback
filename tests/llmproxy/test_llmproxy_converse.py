"""The Converse adapter for Amazon Nova, on constructed fixtures only (W16).

The fixtures follow the Bedrock Converse documentation; none was recorded from a live call. The
HTTP layer is `httpx2.MockTransport`, so URL, headers, body and status handling run for real.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx2
import pytest

from rippleback.llmproxy import ConfigError, ConverseProvider, ProviderError, ProxyConfig
from rippleback.llmproxy.config import BOUND_INPUT_NANO, BOUND_OUTPUT_NANO, PRICES, price_for
from rippleback.llmproxy.converse import from_converse_response, to_converse_request

KEY = "TEST-KEY-NOT-REAL"
PRIMARY = "global.amazon.nova-2-lite-v1:0"
SECOND = "apac.amazon.nova-lite-v1:0"
TOOL = {
    "type": "function",
    "function": {
        "name": "submit_plan",
        "description": "Submit the plan.",
        "parameters": {"type": "object", "properties": {"steps": {"type": "array"}}},
    },
}
BODY = {
    "messages": [
        {"role": "system", "content": "You plan."},
        {"role": "user", "content": "Pay invoice INV000001."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "store_get", "arguments": '{"key": "invoice:INV000001"}'},
                },
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "store_get", "arguments": '{"key": "vendor:V0001"}'},
                },
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": '{"record": {"status": "received"}}'},
        {"role": "tool", "tool_call_id": "c2", "content": '{"record": {"name": "Aster"}}'},
    ],
    "temperature": 0,
    "max_completion_tokens": 300,
    "reasoning_effort": "low",
    "tools": [TOOL],
    "tool_choice": "auto",
}
ANSWER_TOOL = {
    "output": {
        "message": {
            "role": "assistant",
            "content": [
                {"toolUse": {"toolUseId": "tu1", "name": "submit_plan", "input": {"steps": []}}}
            ],
        }
    },
    "stopReason": "tool_use",
    "usage": {"inputTokens": 120, "outputTokens": 30, "totalTokens": 150},
}
ANSWER_TEXT = {
    "output": {"message": {"role": "assistant", "content": [{"text": "All "}, {"text": "done."}]}},
    "stopReason": "end_turn",
    "usage": {"inputTokens": 10, "outputTokens": 4},
}


def config(**changes: Any) -> ProxyConfig:
    values: dict[str, Any] = {
        "provider": "bedrock-converse",
        "api_key": KEY,
        "model": PRIMARY,
        "fallback_model": SECOND,
        "region": "ap-south-1",
    }
    return ProxyConfig(**{**values, **changes})


def test_a_chat_request_maps_to_converse_turns_and_tool_config() -> None:
    request = to_converse_request(BODY)
    assert request["system"] == [{"text": "You plan."}]
    assert request["inferenceConfig"] == {"maxTokens": 300, "temperature": 0}
    assert [t["role"] for t in request["messages"]] == ["user", "assistant", "user"]
    assert request["messages"][1]["content"] == [
        {
            "toolUse": {
                "toolUseId": "c1",
                "name": "store_get",
                "input": {"key": "invoice:INV000001"},
            }
        },
        {"toolUse": {"toolUseId": "c2", "name": "store_get", "input": {"key": "vendor:V0001"}}},
    ]
    results = request["messages"][2]["content"]  # both tool results share one user turn
    assert [r["toolResult"]["toolUseId"] for r in results] == ["c1", "c2"]
    assert results[0]["toolResult"]["content"] == [{"text": '{"record": {"status": "received"}}'}]
    spec = request["toolConfig"]["tools"][0]["toolSpec"]
    assert spec["name"] == "submit_plan" and spec["inputSchema"]["json"]["type"] == "object"
    assert "toolChoice" not in request["toolConfig"]
    assert "reasoning_effort" not in json.dumps(request)


def test_tool_choice_and_neighbouring_turns() -> None:
    required = to_converse_request({**BODY, "tool_choice": "required"})
    assert required["toolConfig"]["toolChoice"] == {"any": {}}
    named = to_converse_request(
        {**BODY, "tool_choice": {"type": "function", "function": {"name": "submit_plan"}}}
    )
    assert named["toolConfig"]["toolChoice"] == {"tool": {"name": "submit_plan"}}
    assert "toolConfig" not in to_converse_request({**BODY, "tool_choice": "none"})
    merged = to_converse_request(
        {"messages": [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]}
    )
    assert merged["messages"] == [{"role": "user", "content": [{"text": "a"}, {"text": "b"}]}]


def test_a_tool_use_answer_maps_to_a_chat_completion_with_its_usage() -> None:
    reply = from_converse_response(ANSWER_TOOL, model=PRIMARY, request_estimate=999)
    choice = reply.response["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["content"] is None
    call = choice["message"]["tool_calls"][0]
    assert call["id"] == "tu1" and call["function"]["name"] == "submit_plan"
    assert json.loads(call["function"]["arguments"]) == {"steps": []}
    assert (reply.input_tokens, reply.output_tokens) == (120, 30)


def test_a_text_answer_joins_blocks_and_missing_usage_is_estimated_high() -> None:
    reply = from_converse_response(ANSWER_TEXT, model=PRIMARY, request_estimate=999)
    assert reply.response["choices"][0]["message"]["content"] == "All done."
    assert reply.response["choices"][0]["finish_reason"] == "stop"
    unmetered = from_converse_response(
        {**ANSWER_TEXT, "usage": {}}, model=PRIMARY, request_estimate=999
    )
    assert unmetered.input_tokens == 999 and unmetered.output_tokens > 0
    cut = from_converse_response(
        {**ANSWER_TEXT, "stopReason": "max_tokens"}, model=PRIMARY, request_estimate=1
    )
    assert cut.response["choices"][0]["finish_reason"] == "length"
    for bad in ({}, {"output": {}}, {**ANSWER_TEXT, "stopReason": "mystery"}, []):
        with pytest.raises(ProviderError):
            from_converse_response(bad, model=PRIMARY, request_estimate=1)


def provider(handler: Any, **changes: Any) -> ConverseProvider:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return ConverseProvider(config(**changes), client)


def test_the_request_goes_to_the_converse_url_with_the_key_as_a_bearer_token() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=ANSWER_TOOL)

    async def run() -> None:
        adapter = provider(handler, endpoint=None)
        reply = await adapter.complete(BODY)
        assert reply.output_tokens == 30 and adapter.used == [PRIMARY]

    asyncio.run(run())
    [request] = seen
    assert request.url.host == "bedrock-runtime.ap-south-1.amazonaws.com"
    assert request.url.raw_path.decode().startswith("/model/global.amazon.nova-2-lite-v1")
    assert request.url.raw_path.decode().endswith("/converse")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content)["toolConfig"]["tools"]


@pytest.mark.parametrize(
    ("status", "errortype"),
    [
        (404, "ResourceNotFoundException"),
        (403, "AccessDeniedException"),
        (503, "ServiceUnavailableException"),
        (429, "ThrottlingException"),
        (408, ""),
    ],
)
def test_a_model_that_cannot_answer_hands_over_to_the_fallback(status: int, errortype: str) -> None:
    called: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        called.append(request.url.raw_path.decode())
        if len(called) == 1:
            return httpx2.Response(
                status, json={"message": f"no {KEY}"}, headers={"x-amzn-errortype": errortype}
            )
        return httpx2.Response(200, json=ANSWER_TEXT)

    async def run() -> None:
        adapter = provider(handler)
        await adapter.complete(BODY)
        assert adapter.used == [SECOND]

    asyncio.run(run())
    assert "nova-2-lite" in called[0] and "nova-lite-v1" in called[1]


def test_a_rejected_request_is_not_retried_and_both_failing_raises_the_last_error() -> None:
    calls: list[int] = []

    def reject(request: httpx2.Request) -> httpx2.Response:
        calls.append(1)
        return httpx2.Response(400, json={"message": f"bad input {KEY}"})

    def down(request: httpx2.Request) -> httpx2.Response:
        calls.append(1)
        return httpx2.Response(503, json={"message": "later"})

    async def run() -> None:
        with pytest.raises(ProviderError) as rejected:
            await provider(reject).complete(BODY)
        assert rejected.value.kind == "invalid_request" and len(calls) == 1
        assert KEY not in rejected.value.message
        calls.clear()
        with pytest.raises(ProviderError) as unavailable:
            await provider(down).complete(BODY)
        assert unavailable.value.kind == "unavailable" and len(calls) == 2
        calls.clear()
        with pytest.raises(ProviderError):
            await provider(down, fallback_model=None).complete(BODY)
        assert len(calls) == 1

    asyncio.run(run())


def test_nova_defaults_come_from_the_provider_and_unknown_prices_use_the_safe_bound() -> None:
    cfg = ProxyConfig.from_env({"RB_LLM_PROVIDER": "bedrock-converse", "RB_LLM_API_KEY": KEY})
    assert (cfg.model, cfg.fallback_model, cfg.region) == (PRIMARY, SECOND, "ap-south-1")
    assert (cfg.input_nano_per_token, cfg.output_nano_per_token) == (
        BOUND_INPUT_NANO,
        BOUND_OUTPUT_NANO,
    )
    assert (BOUND_INPUT_NANO, BOUND_OUTPUT_NANO) == (1000, 5000)  # USD 1 and USD 5 per million
    assert PRIMARY not in PRICES and price_for(PRIMARY).source.startswith("unverified")
    off = ProxyConfig.from_env(
        {
            "RB_LLM_PROVIDER": "bedrock-converse",
            "RB_LLM_API_KEY": KEY,
            "RB_LLM_FALLBACK_MODEL": "none",
        }
    )
    assert off.fallback_model is None
    with pytest.raises(ConfigError, match="needs RB_LLM_API_KEY"):
        ProxyConfig.from_env({"RB_LLM_PROVIDER": "bedrock-converse"})
    gpt = ProxyConfig.from_env({"RB_LLM_PROVIDER": "bedrock", "RB_LLM_API_KEY": KEY})
    assert gpt.model == "openai.gpt-oss-20b-1:0" and gpt.input_nano_per_token == 70
    assert KEY not in repr(cfg)
