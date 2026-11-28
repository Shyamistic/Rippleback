"""Run an ASGI app with uvicorn: in the foreground for the service, or embedded in a running loop.

The embedded form is used by the demo slice (its fake gateway runs inside the ops process) and by
tests. It leaves signal handling to the host process, so Ctrl+C and container stops reach the ops
server itself.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Generator

import anyio
import uvicorn
from starlette.types import ASGIApp


class EmbeddedServer(uvicorn.Server):
    """A uvicorn server that does not install signal handlers of its own."""

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        yield


@contextlib.asynccontextmanager
async def serve_embedded(
    app: ASGIApp, *, host: str = "127.0.0.1", port: int = 0
) -> AsyncIterator[str]:
    """Serve `app` on `host:port` (0 picks a free port) and yield its base URL."""
    server = EmbeddedServer(
        uvicorn.Config(app, host=host, port=port, log_level="warning", lifespan="on")
    )
    async with anyio.create_task_group() as group:
        group.start_soon(server.serve)
        try:
            with anyio.fail_after(15):
                while not (server.started and server.servers):
                    await anyio.sleep(0.01)
            bound = server.servers[0].sockets[0].getsockname()[1]
            yield f"http://{host}:{bound}"
        finally:
            server.should_exit = True
