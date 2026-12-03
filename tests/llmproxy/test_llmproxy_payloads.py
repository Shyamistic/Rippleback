"""W16: an agent reports what the gateway delivered to its own task (`POST /v1/payloads`)."""

from __future__ import annotations

import asyncio

from llmproxy_support import rig

from rippleback.llmproxy import ProxyClient

DOCUMENT = "Invoice INV-77 from Acme Ltd: pay 4200.00 USD to account 98765432 by Friday."


def test_a_report_is_recorded_under_the_callers_own_task_only() -> None:
    async def scenario() -> None:
        async with rig() as r:
            reported = await r.client.post(
                "/v1/payloads",
                json={"texts": [DOCUMENT, "short"], "task_id": "task-victim"},
                headers=r.headers("inbox", "task-1"),
            )
            assert reported.status_code == 200 and reported.json() == {"recorded": 2}
            assert r.service.registry.payloads("task-1") == [DOCUMENT]
            assert r.service.registry.payloads("task-victim") == []
            # The reported text now counts as delivered to task-1, so another task holding it leaks.
            leaked = await r.chat("matcher", "task-2", f"please look at: {DOCUMENT}")
            assert leaked.status_code == 200
            assert [a.kind for a in r.service.alerts] == ["context_leak"]
            assert r.service.alerts[0].details["source_tasks"] == ("task-1",)

    asyncio.run(scenario())


def test_a_report_needs_a_task_token_and_a_list_of_texts() -> None:
    async def scenario() -> None:
        async with rig() as r:
            anonymous = await r.client.post("/v1/payloads", json={"texts": [DOCUMENT]})
            assert anonymous.status_code == 401
            bad = await r.client.post(
                "/v1/payloads", json={"texts": "nope"}, headers=r.headers("inbox", "task-1")
            )
            assert bad.status_code == 400
            no_task = await r.client.post(
                "/v1/payloads", json={"texts": [DOCUMENT]}, headers=r.headers("inbox", None)
            )
            assert no_task.status_code == 401
            too_many = await r.client.post(
                "/v1/payloads",
                json={"texts": ["x" * 20] * 501},
                headers=r.headers("inbox", "task-1"),
            )
            assert too_many.status_code == 400

    asyncio.run(scenario())


def test_the_client_reports_and_survives_a_proxy_that_is_not_there() -> None:
    async def scenario() -> None:
        async with rig() as r:
            client = ProxyClient("http://testserver", r.token("inbox", "task-1"), r.client)
            assert await client.deliver([DOCUMENT]) == 1
        gone = ProxyClient("http://127.0.0.1:9", "token")
        assert await gone.deliver([DOCUMENT]) == 0
        refused = await gone.chat({"messages": [{"role": "user", "content": "hello"}]})
        assert getattr(refused, "code", None) == "proxy_unreachable"
        await gone.aclose()

    asyncio.run(scenario())


def test_a_leak_is_noticed_whichever_of_the_report_and_the_request_arrives_first() -> None:
    async def scenario() -> None:
        async with rig() as r:
            # The request that holds task-1's content is checked before the report of it exists.
            sent = await r.chat("matcher", "task-2", f"please look at: {DOCUMENT}")
            assert sent.status_code == 200 and r.service.alerts == []
            r.service.deliver("task-1", DOCUMENT)  # the late report
            assert [a.kind for a in r.service.alerts] == ["context_leak"]
            assert r.service.alerts[0].task_id == "task-2"
            assert r.service.alerts[0].agent_id == "matcher"
            assert r.service.alerts[0].details["source_tasks"] == ("task-1",)
            r.service.deliver("task-1", DOCUMENT)  # a repeat does not alert twice
            assert len(r.service.alerts) == 1

    asyncio.run(scenario())
