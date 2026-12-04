"""The console API as an ASGI application (routes of `contracts/console_api.md`)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Final

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from .backends import open_backend
from .config import ConsoleConfig
from .control import ConsoleError
from .service import ConsoleService

__all__ = ["create_app"]

logger = logging.getLogger("rippleback.console_api")
BATCH: Final = 100
REPLAY_SECONDS: Final = 6.0  # the first replay of a long log takes at most this long

Handler = Callable[[Request, ConsoleService], Awaitable[Any]]


def create_app(config: ConsoleConfig) -> Starlette:
    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with open_backend(config) as backend:
            app.state.service = ConsoleService(backend)
            app.state.config = config
            try:
                yield
            finally:
                await app.state.service.close()

    routes: list[Any] = [
        WebSocketRoute("/stream", _stream),
        WebSocketRoute("/api/stream", _stream),
        Mount("/api", routes=_rest()),
        *_rest(),
    ]
    if config.static_dir is not None and config.static_dir.is_dir():
        routes.append(Mount("/", StaticFiles(directory=config.static_dir, html=True)))
    return Starlette(routes=routes, lifespan=lifespan)


def _rest() -> list[Route]:
    def get(path: str, handler: Handler) -> Route:
        return Route(path, _wrap(handler), methods=["GET"])

    def post(path: str, handler: Handler) -> Route:
        return Route(path, _wrap(handler, body=True), methods=["POST"])

    return [
        get("/health", _health),
        get("/incidents", _incidents),
        get("/incidents/{incident_id}/graph", _graph),
        get("/preview", _preview),
        get("/receipt", _receipt),
        get("/baselines/{incident_id}", _baselines),
        get("/containment", _containment),
        get("/events", _events),
        get("/verify", _verification),
        post("/approve", _approve),
        post("/execute", _execute),
        post("/contain", _contain),
        post("/verify", _verify),
        post("/agents/{agent_id}/quarantine", _quarantine),
        post("/agents/{agent_id}/release", _release),
    ]


def _wrap(handler: Handler, *, body: bool = False) -> Callable[[Request], Awaitable[Response]]:
    async def endpoint(request: Request) -> Response:
        service: ConsoleService = request.app.state.service
        try:
            if body:
                request.state.body = await _json_body(request)
            return JSONResponse(await handler(request, service))
        except ConsoleError as error:
            return _error(error.status, error.code, error.message)

    return endpoint


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status)


async def _json_body(request: Request) -> dict[str, Any]:
    """POST bodies are JSON with the JSON content type, which a page on another origin cannot
    send without a CORS preflight that this service never answers."""
    if "application/json" not in request.headers.get("content-type", ""):
        raise ConsoleError(400, "INVALID_REQUEST", "Content-Type must be application/json")
    try:
        body = await request.json()
    except ValueError:
        raise ConsoleError(400, "INVALID_REQUEST", "the body is not valid JSON") from None
    if not isinstance(body, dict):
        raise ConsoleError(400, "INVALID_REQUEST", "the body must be a JSON object")
    return body


def _text(body: dict[str, Any], name: str, *, required: bool = True) -> str:
    value = body.get(name)
    if isinstance(value, str) and value.strip():
        return value.strip()
    if required:
        raise ConsoleError(400, "INVALID_REQUEST", f"{name} is required")
    return ""


def _query(request: Request, name: str) -> str:
    value = request.query_params.get(name)
    if not value:
        raise ConsoleError(400, "INVALID_REQUEST", f"{name} is required")
    return value


async def _health(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.health()


async def _incidents(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return {"incidents": await service.incidents()}


async def _graph(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.graph(request.path_params["incident_id"])


async def _preview(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.preview(_query(request, "incident_id"))


async def _receipt(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.receipt(_query(request, "incident_id"))


async def _baselines(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.baselines(request.path_params["incident_id"])


async def _containment(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.containment()


async def _events(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    since = _int(request.query_params.get("since_seq"), 1)
    limit = max(1, min(_int(request.query_params.get("limit"), 20), BATCH))
    return {"events": await service.events(since, limit)}


async def _verification(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    incident_id = _query(request, "incident_id")
    return service.verification(incident_id) or {"incident_id": incident_id, "verdict": None}


async def _approve(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    body = request.state.body
    return await service.approve(_text(body, "incident_id"), _text(body, "approved_by"))


async def _execute(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.execute(_text(request.state.body, "incident_id"))


async def _contain(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    body = request.state.body
    return await service.contain(
        _text(body, "incident_id"), _text(body, "agent_id", required=False) or None
    )


async def _verify(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.verify(_text(request.state.body, "incident_id"))


async def _quarantine(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    reason = _text(request.state.body, "reason", required=False)
    return await service.quarantine(request.path_params["agent_id"], reason)


async def _release(request: Request, service: ConsoleService) -> Any:  # noqa: ANN401
    return await service.release(request.path_params["agent_id"])


def _int(raw: str | None, default: int) -> int:
    try:
        return int(raw) if raw else default
    except ValueError:
        raise ConsoleError(400, "INVALID_REQUEST", "a number was expected") from None


# ----- WebSocket: GET /stream?incident_id= ---------------------------------------------------


async def _stream(socket: WebSocket) -> None:
    service: ConsoleService = socket.app.state.service
    config: ConsoleConfig = socket.app.state.config
    await socket.accept()
    incident_id = socket.query_params.get("incident_id", "")
    try:
        incident = next(
            (i for i in await service.incidents() if i["incident_id"] == incident_id), None
        )
        if incident is None:
            await socket.close(1008, "Unknown incident")
            return
        with contextlib.suppress(WebSocketDisconnect, ConnectionError, RuntimeError):
            await _pump(socket, service, config, incident)
    except ConsoleError as error:
        with contextlib.suppress(RuntimeError):
            await socket.close(1011, error.message[:100])


async def _pump(
    socket: WebSocket, service: ConsoleService, config: ConsoleConfig, incident: dict[str, Any]
) -> None:
    incident_id = str(incident["incident_id"])
    replay_id = f"replay_{incident_id}_{service.revision}"
    next_seq = _int(socket.query_params.get("from_seq"), int(incident["log_range"]["from_seq"]))
    head_seq, head_hash = await service.backend.head()
    total = max(1, head_seq - next_seq + 1)
    delay = min(config.pace_ms / 1000, REPLAY_SECONDS / total)
    first = await service.events(next_seq, 1)
    await socket.send_json(
        {
            "type": "replay_started",
            "incident_id": incident_id,
            "replay_id": replay_id,
            "from_seq": next_seq,
            "to_seq": head_seq,
            "started_at": first[0]["ts"] if first else "",
            "head_seq": head_seq,
            "head_hash": head_hash,
        }
    )
    complete = False
    seen_revision = service.revision
    last_ts = first[0]["ts"] if first else ""
    while True:
        batch = await service.events(next_seq, BATCH)
        for event in batch:
            await socket.send_json(
                {
                    "type": "event",
                    "incident_id": incident_id,
                    "replay_id": replay_id,
                    "event": event,
                }
            )
            next_seq, last_ts = int(event["seq"]) + 1, event["ts"]
            granted = _granted(event)
            if granted is not None:
                await socket.send_json({"type": "approval", "incident_id": incident_id, **granted})
            if not complete and delay > 0:
                await asyncio.sleep(delay)
        if len(batch) == BATCH:
            continue
        if not complete:
            complete = True
            head_seq, head_hash = await service.backend.head()
            await socket.send_json(
                {
                    "type": "replay_complete",
                    "incident_id": incident_id,
                    "replay_id": replay_id,
                    "completed_at": last_ts,
                    "head_seq": head_seq,
                    "head_hash": head_hash,
                }
            )
        if service.revision != seen_revision:
            seen_revision = service.revision
            await socket.send_json(
                {"type": "state", "incident_id": incident_id, "revision": seen_revision}
            )
        await asyncio.sleep(config.poll_ms / 1000)


def _granted(event: dict[str, Any]) -> dict[str, Any] | None:
    """The `approval` stream message for a granted approval event, when its payload is present."""
    payload = event.get("payload") or {}
    if event.get("kind") != "approval" or payload.get("decision") != "granted":
        return None
    return {
        "approved_by": payload.get("approved_by", "operator"),
        "approved_at": event["ts"],
        "status": "approved",
        "ledger_seq": event["seq"],
        "ledger_hash": event.get("hash", ""),
    }
