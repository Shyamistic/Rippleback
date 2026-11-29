"""A stand-in for the Bedrock Runtime chat-completions endpoint, for the Docker rehearsal (W18).

`python -m rippleback.llmproxy.fake_server` serves `POST /openai/v1/chat/completions` with the
answers of `FakeProvider`, and checks the bearer token against `RB_FAKE_PROVIDER_KEY`. It lets the
proxy container run its real Bedrock adapter over HTTP with no AWS account and no spend. It is a
simulation of the provider's address, not of the provider's behaviour. `GET /_stats` reports how
many calls arrived and how many carried the right credential.
"""

from __future__ import annotations

import hmac
import os
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .providers import FakeProvider
from .types import ProviderError


def build_fake_provider_app(expected_key: str) -> Starlette:
    provider = FakeProvider()
    stats = {"calls": 0, "authorized": 0, "unauthorized": 0}

    async def completions(request: Request) -> Response:
        stats["calls"] += 1
        given = request.headers.get("authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {expected_key}".encode()):
            stats["unauthorized"] += 1
            return JSONResponse(
                {"message": "The security token included in the request is invalid."},
                403,
                {"x-amzn-errortype": "AccessDeniedException"},
            )
        stats["authorized"] += 1
        body: dict[str, Any] = await request.json()
        try:
            reply = await provider.complete(body)
        except ProviderError as error:
            return JSONResponse({"message": error.message}, error.status)
        return JSONResponse(reply.response)

    async def get_stats(_: Request) -> Response:
        return JSONResponse(stats)

    return Starlette(
        routes=[
            Route("/openai/v1/chat/completions", completions, methods=["POST"]),
            Route("/_stats", get_stats),
        ]
    )


def main() -> None:
    key = os.environ.get("RB_FAKE_PROVIDER_KEY", "")
    if not key:
        raise SystemExit("RB_FAKE_PROVIDER_KEY is required")
    port = int(os.environ.get("RB_FAKE_PROVIDER_PORT", "8080"))
    uvicorn.run(
        build_fake_provider_app(key),
        host="0.0.0.0",
        port=port,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
