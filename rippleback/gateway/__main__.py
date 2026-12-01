"""Run the gateway: `python -m rippleback.gateway` (settings in config.py)."""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
from typing import Any

import uvicorn

from .config import GatewaySettings
from .wiring import build_from_settings

_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with the `extra` fields (task_id, call_id, seq ...) inline."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry.update({k: v for k, v in record.__dict__.items() if k not in _STANDARD})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def _bind(host: str, port: int) -> socket.socket:
    family, kind, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
    sock = socket.socket(family, kind, proto)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(address)
    sock.set_inheritable(True)
    return sock


def main() -> None:
    settings = GatewaySettings.from_env(os.environ)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=settings.log_level, handlers=[handler], force=True)
    gateway = build_from_settings(settings)
    sockets = [_bind(settings.agent_host, settings.agent_port)]
    if settings.control_token:
        sockets.append(_bind(settings.control_host, settings.control_port))
    # proxy_headers=False: the gateway decides whose X-Forwarded-For to believe.
    config = uvicorn.Config(
        gateway.asgi,
        interface="asgi3",
        loop=settings.event_loop(),
        lifespan="on",
        log_config=None,
        access_log=False,
        proxy_headers=False,
        timeout_graceful_shutdown=5,
    )
    uvicorn.Server(config).run(sockets=sockets)


if __name__ == "__main__":
    main()
