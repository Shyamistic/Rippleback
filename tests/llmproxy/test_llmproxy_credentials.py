"""W18: no provider credential is reachable from an agent process.

Four angles: nothing the proxy returns to an agent carries the key (success, error and cap
answers, and the provider's own error text); the proxy's logs, cache files and config repr do not
hold it; only `config.py` reads the variable; and the compose overlay gives it to the proxy
container alone. The Docker side (an agent container's environment, a blocked direct call) is
`deploy/llmproxy_check.py`.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import httpx2
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from llmproxy_support import ADMIN, GATEWAY_ID, public_b64, rig

from rippleback.gateway.sources import IdSource, SystemClock
from rippleback.gateway.tokens import TokenService
from rippleback.llmproxy import BedrockProvider, ProxyConfig, build_proxy

REPO = Path(__file__).resolve().parents[2]
KEY = "SECRET-PROVIDER-KEY-7f3a9c"


def everything(response: httpx2.Response) -> str:
    return response.text + repr(dict(response.headers))


def test_nothing_the_proxy_returns_to_an_agent_carries_the_key(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with rig(api_key=KEY, cache_dir=str(tmp_path)) as r:
            seen = [
                await r.chat("matcher", "task-1", "an ordinary request"),
                await r.chat("matcher", "task-1", "an ordinary request"),
                await r.chat("matcher", "task-1", "fail please [[fail:access_denied]]"),
                await r.chat("matcher", "task-1", "x", stream=True),
                await r.client.post("/v1/chat/completions", json={}),
                await r.client.get("/admin/spend"),
            ]
            admin = {"authorization": f"Bearer {ADMIN}"}
            seen.append(await r.client.get("/admin/spend", headers=admin))
            seen.append(await r.client.get("/admin/alerts", headers=admin))
            for response in seen:
                assert KEY not in everything(response)
            assert KEY not in repr(r.service.config)
            assert KEY not in repr(list(r.service.log))
            for path in tmp_path.iterdir():
                assert KEY not in path.read_text(encoding="utf-8")

    asyncio.run(scenario())


def test_a_provider_error_that_echoes_the_key_is_scrubbed_before_the_agent_sees_it() -> None:
    async def scenario() -> None:
        def provider_side(request: httpx2.Request) -> httpx2.Response:
            presented = request.headers["authorization"]
            return httpx2.Response(
                403,
                json={"message": f"rejected {presented} and key {KEY}"},
                headers={"x-amzn-errortype": "SomethingElse"},
            )

        signing = Ed25519PrivateKey.generate()
        config = ProxyConfig(
            provider="bedrock",
            api_key=KEY,
            endpoint="https://provider.invalid",
            spend_cap_minor=100,
            gateway_id=GATEWAY_ID,
            token_public_key=public_b64(signing),
        )
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(provider_side))
        app, _ = build_proxy(config, BedrockProvider(config, client))
        tokens = TokenService(
            audience=GATEWAY_ID, signing_key=signing, clock=SystemClock(), ids=IdSource("c")
        )
        token = tokens.issue("matcher", "matcher", task_id="task-1").token
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://proxy.test"
        ) as agent:
            response = await agent.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hello"}]},
                headers={"authorization": f"Bearer {token}"},
            )
        await client.aclose()
        assert response.status_code == 502
        assert KEY not in everything(response)

    asyncio.run(scenario())


def test_only_the_proxy_config_reads_the_provider_credential() -> None:
    readers = []
    for folder in ("rippleback", "agents", "harness", "baselines"):
        for path in sorted((REPO / folder).rglob("*.py")):
            if ".venv" in path.parts:
                continue
            if "RB_LLM_API_KEY" in path.read_text(encoding="utf-8"):
                readers.append(path.relative_to(REPO).as_posix())
    assert readers == ["rippleback/llmproxy/config.py"]


def services(text: str) -> dict[str, str]:
    body = text.split("\nservices:\n", 1)[1]
    parts = re.split(r"^  ([a-z][a-z0-9-]*):\n", body, flags=re.MULTILINE)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def test_the_compose_overlay_gives_the_key_to_the_proxy_container_alone() -> None:
    text = (REPO / "deploy" / "compose.llmproxy.yaml").read_text(encoding="utf-8")
    blocks = services(text)
    assert set(blocks) == {"llmproxy", "fake-provider", "gateway", "agent"}
    assert "RB_LLM_API_KEY: ${RB_LLM_API_KEY:-}" in blocks["llmproxy"]
    assert "RB_LLM_API_KEY: !reset null" in blocks["gateway"]
    assert "KEY" not in blocks["agent"]
    assert "KEY" not in blocks["gateway"].replace("RB_LLM_API_KEY: !reset null", "")
    assert "networks: [agent_net]" not in blocks["fake-provider"]
    assert "networks: [provider_net]" in blocks["fake-provider"]
