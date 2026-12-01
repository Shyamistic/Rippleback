"""The proxy's HTTP surface (W18).

Agent routes (a task token, `Authorization: Bearer ...`):

- `POST /v1/chat/completions`: OpenAI-compatible, non-streaming. 200 with the completion, 402
  with a `limit_reached` error when the global cap does not allow the call, 400 for a request the
  proxy does not accept, and the provider's mapped status (429, 502, 503, 504) when it fails.
- `POST /v1/payloads` `{"texts": ["..."]}`: what the gateway delivered to the caller's own task, as
  the agent reports it. It records only under the token's `task_id`, so an agent cannot claim
  content for another task. The report is the agent's word: a hostile agent can leave content out,
  and the gateway's own report through `/admin/payloads` is the stronger source.
- `GET /healthz`.

Admin routes (`Authorization: Bearer $RB_LLMPROXY_ADMIN_TOKEN`, held by the gateway and the ops
server, never by an agent; off when the token is unset):

- `POST /admin/payloads` `{"task_id": "...", "texts": ["..."]}`: content delivered to a task.
- `GET /admin/alerts`, `GET /admin/spend`.

Responses carry `x-rb-cache: hit|miss`. The body of a replay is byte-identical to the original.
"""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .auth import AuthError, TokenAuthenticator
from .service import ProxyService
from .types import Completed, LimitReached

JSON = "application/json"
MAX_REPORTED_TEXTS = 500
MAX_REPORTED_CHARS = 200_000


def build_app(
    service: ProxyService,
    authenticator: TokenAuthenticator,
    on_close: Callable[[], Awaitable[None]] | None = None,
) -> Starlette:
    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if on_close is not None:
                await on_close()

    async def healthz(_: Request) -> Response:
        return JSONResponse({"status": "ok", "service": "rippleback-llmproxy"})

    async def chat(request: Request) -> Response:
        try:
            caller = authenticator.authenticate(request.headers.get("authorization"))
        except AuthError as error:
            return _error(error.status, "unauthorized", error.message)
        try:
            raw: object = await request.json()
        except ValueError:
            return _error(400, "invalid_request", "the body is not JSON")
        result = await service.chat(caller, raw)
        if isinstance(result, Completed):
            headers = {"x-rb-cache": "hit" if result.cache_hit else "miss"}
            return Response(result.body, 200, headers, JSON)
        if isinstance(result, LimitReached):
            return JSONResponse(result.error_body(), status_code=402)
        return JSONResponse(result.error_body(), status_code=result.status)

    def admin(request: Request) -> Response | None:
        expected = service.config.admin_token
        if not expected:
            return _error(404, "not_found", "no such route")
        given = request.headers.get("authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {expected}".encode()):
            return _error(401, "unauthorized", "the admin token is wrong")
        return None

    async def delivered(request: Request) -> Response:
        """An agent reports what the gateway handed to its own task (W16)."""
        try:
            caller = authenticator.authenticate(request.headers.get("authorization"))
        except AuthError as error:
            return _error(error.status, "unauthorized", error.message)
        try:
            body: Any = await request.json()
        except ValueError:
            return _error(400, "invalid_request", "the body is not JSON")
        texts = body.get("texts") if isinstance(body, dict) else None
        if not isinstance(texts, list) or len(texts) > MAX_REPORTED_TEXTS:
            return _error(
                400, "invalid_request", f"texts must be a list of at most {MAX_REPORTED_TEXTS}"
            )
        recorded = 0
        for text in texts:
            if isinstance(text, str) and len(text) <= MAX_REPORTED_CHARS:
                service.deliver(caller.task_id, text)
                recorded += 1
        return JSONResponse({"recorded": recorded})

    async def payloads(request: Request) -> Response:
        if (denied := admin(request)) is not None:
            return denied
        try:
            body: Any = await request.json()
        except ValueError:
            return _error(400, "invalid_request", "the body is not JSON")
        task, texts = body.get("task_id"), body.get("texts")
        if not isinstance(task, str) or not isinstance(texts, list):
            return _error(400, "invalid_request", "task_id and texts are required")
        for text in texts:
            if isinstance(text, str):
                service.deliver(task, text)
        return JSONResponse({"recorded": len(texts)})

    async def alerts(request: Request) -> Response:
        if (denied := admin(request)) is not None:
            return denied
        return JSONResponse({"alerts": [a.as_dict() for a in service.alerts]})

    async def spend(request: Request) -> Response:
        if (denied := admin(request)) is not None:
            return denied
        return JSONResponse(service.spend())

    return Starlette(
        lifespan=lifespan,
        routes=[
            Route("/healthz", healthz),
            Route("/v1/chat/completions", chat, methods=["POST"]),
            Route("/v1/payloads", delivered, methods=["POST"]),
            Route("/admin/payloads", payloads, methods=["POST"]),
            Route("/admin/alerts", alerts),
            Route("/admin/spend", spend),
        ],
    )


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"type": code, "code": code, "message": message}}, status)
