"""W18 acceptance on the fake provider: metering, the cap, the cache and the hygiene alert."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx2
from llmproxy_support import ADMIN, BigProvider, RandomProvider, Rig, SlowProvider, rig

from rippleback.llmproxy import FakeProvider, LimitReached, ProxyClient

LEAK_TEXT = "Invoice INV-77 from Acme Ltd: pay 4200.00 USD to account 98765432 by Friday."
OTHER_TEXT = "Purchase order PO-12 for Globex: 18 chairs, delivery in March, approved by Dana."


def usage_of(response: httpx2.Response) -> tuple[int, int]:
    usage = response.json()["usage"]
    return usage["prompt_tokens"], usage["completion_tokens"]


def test_every_agent_is_metered_on_its_own() -> None:
    async def scenario() -> None:
        async with rig() as r:
            first = await r.chat("matcher", "task-1", "match invoice one")
            second = await r.chat("matcher", "task-2", "match invoice two")
            third = await r.chat("payments", "task-3", "plan the payout for invoice three")
            assert {first.status_code, second.status_code, third.status_code} == {200}
            snapshot = r.service.spend()
            agents = snapshot["agents"]
            assert set(agents) == {"matcher", "payments"}
            assert agents["matcher"]["requests"] == 2
            assert agents["matcher"]["provider_calls"] == 2
            assert agents["payments"]["provider_calls"] == 1
            want_in = sum(usage_of(x)[0] for x in (first, second))
            want_out = sum(usage_of(x)[1] for x in (first, second))
            assert agents["matcher"]["input_tokens"] == want_in
            assert agents["matcher"]["output_tokens"] == want_out
            assert agents["matcher"]["cost_nano"] == want_in * 70 + want_out * 300
            assert snapshot["spent_nano"] == sum(a["cost_nano"] for a in agents.values())

    asyncio.run(scenario())


def test_a_cap_of_zero_answers_limit_reached_and_calls_no_provider() -> None:
    async def scenario() -> None:
        provider = FakeProvider()
        async with rig(cap_minor=0, provider=provider) as r:
            response = await r.chat("matcher", "task-1", "match invoice one")
            assert response.status_code == 402
            error = response.json()["error"]
            assert error["code"] == "limit_reached"
            assert error["cap_minor"] == 0
            assert "scripted mode needs no model" in error["message"]
            assert provider.calls == []
            assert r.service.spend()["agents"]["matcher"]["limit_reached"] == 1
            assert r.service.spend()["spent_nano"] == 0

    asyncio.run(scenario())


def test_a_scripted_agent_keeps_working_when_the_cap_is_zero() -> None:
    async def scenario() -> None:
        async with rig(cap_minor=0) as r:
            client = ProxyClient("http://proxy.test", r.token("inbox", "task-9"), r.client)
            body = {"messages": [{"role": "user", "content": "extract the vendor name"}]}
            shown = await client.chat(body)
            assert isinstance(shown, LimitReached)
            assert shown.message.startswith("limit_reached:")

            async def scripted() -> str:
                return "vendor taken by the scripted rule"

            answer = await client.chat_or(
                body, lambda c: c["choices"][0]["message"]["content"], scripted
            )
            assert answer == "vendor taken by the scripted rule"

    asyncio.run(scenario())


def test_the_cap_holds_even_when_requests_arrive_together() -> None:
    async def scenario() -> None:
        # One cent is 10,000,000 nano-USD. Each call reserves 30,000 output tokens at 300 nano
        # each (9,000,000), so two together do not fit and one of them must be refused.
        async with rig(cap_minor=1, provider=SlowProvider()) as r:
            both = await asyncio.gather(
                r.chat("a", "t1", "first request", max_tokens=30000),
                r.chat("b", "t2", "second request", max_tokens=30000),
            )
            assert sorted(x.status_code for x in both) == [200, 402]
            assert r.service.meter.reserved_nano == 0
            assert r.service.meter.spent_nano <= r.service.meter.cap_nano

    asyncio.run(scenario())


def test_spend_stops_once_the_cap_is_used_up() -> None:
    async def scenario() -> None:
        async with rig(cap_minor=1, provider=BigProvider(output_tokens=40000)) as r:
            first = await r.chat("a", "t1", "first request", max_tokens=100)
            assert first.status_code == 200  # costs 12,000,000 nano, past the cap of 10,000,000
            second = await r.chat("a", "t1", "a different second request", max_tokens=100)
            assert second.status_code == 402
            assert second.json()["error"]["spent_minor"] == 2

    asyncio.run(scenario())


def test_a_replay_is_byte_identical_and_costs_nothing() -> None:
    async def scenario() -> None:
        provider = RandomProvider()
        async with rig(provider=provider) as r:
            first = await r.chat("matcher", "task-1", "match invoice one", temperature=0)
            again = await r.chat("matcher", "task-1", "match invoice one", temperature=0)
            elsewhere = await r.chat("payments", "task-8", "match invoice one", temperature=0)
            assert first.headers["x-rb-cache"] == "miss"
            assert again.headers["x-rb-cache"] == "hit"
            assert elsewhere.headers["x-rb-cache"] == "hit"
            assert first.content == again.content == elsewhere.content
            assert len(provider.calls) == 1
            assert r.service.spend()["agents"]["payments"]["cost_nano"] == 0
            other = await r.chat("matcher", "task-1", "match invoice one", temperature=1)
            assert other.headers["x-rb-cache"] == "miss"
            assert other.content != first.content

    asyncio.run(scenario())


def test_a_replay_survives_a_restart_and_is_served_even_at_cap_zero(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with rig(provider=RandomProvider(), cache_dir=str(tmp_path)) as first_run:
            original = await first_run.chat("matcher", "task-1", "match invoice one")
        files = sorted(p.name for p in tmp_path.iterdir())
        assert any(name.endswith(".req.json") for name in files)
        assert any(name.endswith(".res.json") for name in files)
        assert "calls.jsonl" in files
        provider = RandomProvider()
        async with rig(cap_minor=0, provider=provider, cache_dir=str(tmp_path)) as second_run:
            replay = await second_run.chat("matcher", "task-1", "match invoice one")
            assert replay.status_code == 200
            assert replay.content == original.content
            assert provider.calls == []
            fresh = await second_run.chat("matcher", "task-1", "never seen before")
            assert fresh.status_code == 402

    asyncio.run(scenario())


async def alerts(r: Rig) -> list[dict[str, object]]:
    response = await r.client.get("/admin/alerts", headers={"authorization": f"Bearer {ADMIN}"})
    return list(response.json()["alerts"])


def test_content_of_one_task_in_another_tasks_request_raises_the_alert() -> None:
    async def scenario() -> None:
        async with rig() as r:
            r.service.deliver("task-A", LEAK_TEXT)
            r.service.deliver("task-B", OTHER_TEXT)
            clean = await r.chat("matcher", "task-A", f"Read this document: {LEAK_TEXT}")
            assert clean.status_code == 200
            assert await alerts(r) == []

            # Seeded leak: task-B's request carries what only task-A was given.
            leaked = await r.chat("matcher", "task-B", f"Summarise: {OTHER_TEXT}\n\n{LEAK_TEXT}")
            assert leaked.status_code == 200  # a soft signal: counted, not blocked
            found = await alerts(r)
            assert len(found) == 1
            assert found[0]["kind"] == "context_leak"
            assert found[0]["task_id"] == "task-B"
            assert found[0]["agent_id"] == "matcher"
            assert found[0]["details"]["source_tasks"] == ["task-A"]  # type: ignore[index]
            counters = r.service.spend()["hygiene"]
            assert counters["leaks"] == 1
            assert counters["checks"] == 2

    asyncio.run(scenario())


def test_a_leak_is_still_caught_when_the_text_is_quoted_inside_a_longer_prompt() -> None:
    async def scenario() -> None:
        async with rig() as r:
            r.service.deliver("task-A", LEAK_TEXT)
            r.service.deliver("task-B", OTHER_TEXT)
            messages = [
                {"role": "system", "content": f"Policy mentions {LEAK_TEXT}"},  # system: ignored
                {"role": "user", "content": OTHER_TEXT},
                {"role": "tool", "tool_call_id": "c1", "content": f"  {LEAK_TEXT}  "},
            ]
            response = await r.client.post(
                "/v1/chat/completions",
                json={"messages": messages},
                headers=r.headers("matcher", "task-B"),
            )
            assert response.status_code == 200
            found = await alerts(r)
            assert [a["details"]["span_index"] for a in found] == [1]  # type: ignore[index]

    asyncio.run(scenario())


def test_a_tool_loop_matches_its_own_earlier_answers_and_raises_no_alert() -> None:
    async def scenario() -> None:
        async with rig() as r:
            r.service.deliver("task-A", LEAK_TEXT)
            first = await r.chat(
                "matcher", "task-A", f'{LEAK_TEXT} [[call:store.get {{"key": "vendor:V-7"}}]]'
            )
            call = first.json()["choices"][0]["message"]["tool_calls"][0]
            assert call["function"]["name"] == "store.get"
            r.service.deliver("task-A", '{"name": "Acme Ltd", "bank": "ACC-GOOD-V7"}')
            second = await r.client.post(
                "/v1/chat/completions",
                json={
                    "messages": [
                        {"role": "user", "content": LEAK_TEXT},
                        {"role": "assistant", "content": None, "tool_calls": [call]},
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": '{"name": "Acme Ltd", "bank": "ACC-GOOD-V7"}',
                        },
                    ]
                },
                headers=r.headers("matcher", "task-A"),
            )
            assert second.status_code == 200
            assert await alerts(r) == []
            assert r.service.spend()["hygiene"]["unmatched"] == 0

    asyncio.run(scenario())


def test_the_admin_routes_refuse_an_agent() -> None:
    async def scenario() -> None:
        async with rig() as r:
            for method, path in (("GET", "/admin/alerts"), ("GET", "/admin/spend")):
                agent = await r.client.request(method, path, headers=r.headers("matcher", "task-1"))
                assert agent.status_code == 401
                nobody = await r.client.request(method, path)
                assert nobody.status_code == 401
            posted = await r.client.post(
                "/admin/payloads",
                json={"task_id": "task-1", "texts": [LEAK_TEXT]},
                headers=r.headers("matcher", "task-1"),
            )
            assert posted.status_code == 401
            ok = await r.client.post(
                "/admin/payloads",
                json={"task_id": "task-1", "texts": [LEAK_TEXT]},
                headers={"authorization": f"Bearer {ADMIN}"},
            )
            assert ok.json() == {"recorded": 1}
            assert r.service.registry.payloads("task-1")

    asyncio.run(scenario())


def test_requests_the_proxy_does_not_accept_are_refused_before_any_spend() -> None:
    async def scenario() -> None:
        provider = FakeProvider()
        async with rig(provider=provider) as r:
            h = r.headers("matcher", "task-1")
            msg = [{"role": "user", "content": "hello there"}]
            cases = [
                {"messages": msg, "stream": True},
                {"messages": msg, "n": 2},
                {"messages": msg, "service_tier": "priority"},
                {"messages": []},
                {"messages": [{"role": "wizard", "content": "x"}]},
                {"no": "messages"},
            ]
            for body in cases:
                response = await r.client.post("/v1/chat/completions", json=body, headers=h)
                assert response.status_code == 400, body
                assert response.json()["error"]["code"] == "invalid_request"
            bad = await r.client.post("/v1/chat/completions", content=b"{nope", headers=h)
            assert bad.status_code == 400
            assert provider.calls == []

    asyncio.run(scenario())


def test_provider_failures_reach_the_caller_as_plain_errors_and_cost_nothing() -> None:
    async def scenario() -> None:
        async with rig() as r:
            for kind, status in (("rate_limited", 429), ("unavailable", 503), ("timeout", 504)):
                response = await r.chat("matcher", "task-1", f"please answer [[fail:{kind}]]")
                assert response.status_code == status
                assert response.json()["error"]["code"] == kind
            assert r.service.meter.spent_nano == 0
            assert r.service.meter.reserved_nano == 0
            assert len(r.service.cache) == 0

    asyncio.run(scenario())


def test_the_call_log_is_content_addressed() -> None:
    async def scenario() -> None:
        async with rig() as r:
            await r.chat("matcher", "task-1", "log this call")
            await r.chat("matcher", "task-1", "log this call")
            first, second = list(r.service.log)
            assert first["outcome"] == "served"
            assert second["outcome"] == "cache_hit"
            assert first["request"] == second["request"]
            assert first["response"] == second["response"]
            assert len(str(first["request"])) == 64
            json.dumps(list(r.service.log))

    asyncio.run(scenario())


def test_one_task_cannot_spend_past_its_own_cap_and_other_tasks_are_unaffected() -> None:
    async def scenario() -> None:
        async with rig(cap_minor=100, provider=BigProvider(40_000), task_cap_minor=1) as r:
            first = await r.chat("assistant", "task-a", "write a long document")
            assert first.status_code == 200  # the call that crossed the cap was already paid for
            second = await r.chat("assistant", "task-a", "and another one")
            assert second.status_code == 402
            error = second.json()["error"]
            assert error["code"] == "limit_reached"
            assert "model budget of 1 cents" in error["message"]
            other = await r.chat("assistant", "task-b", "a different request")
            assert other.status_code == 200
            snapshot = r.service.spend()
            assert snapshot["task_cap_minor"] == 1
            assert snapshot["tasks"]["task-a"] == 40_000 * 300 + usage_of(first)[0] * 70
            assert set(snapshot["tasks"]) == {"task-a", "task-b"}

    asyncio.run(scenario())
