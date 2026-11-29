"""Run the ops MCP endpoint: `python -m rippleback.ops`. Settings come from RB_OPS_* variables."""

from __future__ import annotations

import logging
import os
import sys

import uvicorn

from .backend import OpsBackend
from .config import ConfigError, OpsConfig
from .server import OpsServer

__all__ = ["build_backend", "main"]


def build_backend(config: OpsConfig) -> OpsBackend:
    """The configured adapter. Imported lazily so each one loads only what it needs."""
    if config.backend == "slice":
        from .slice import SliceBackend

        return SliceBackend(config.slice)
    if config.backend == "simulation":
        from .sim_backend import SimulationBackend

        return SimulationBackend(config)
    from .gateway_backend import GatewayBackend

    return GatewayBackend(config)


def main() -> int:
    try:
        config = OpsConfig.from_env(os.environ)
    except ConfigError as error:
        print(f"rippleback-ops: {error}", file=sys.stderr)
        return 2
    logging.basicConfig(level=config.log_level, format="%(message)s", stream=sys.stdout)
    for noisy in ("httpx", "httpx2", "mcp"):
        # One line per HTTP request from the SDK and the slice's own agents would drown the
        # ops server's structured tool_call lines.
        logging.getLogger(noisy).setLevel(max(logging.WARNING, logging.getLogger().level))
    server = OpsServer(config, build_backend(config))
    uvicorn.run(
        server.build_app(),
        host=config.host,
        port=config.port,
        log_level=config.log_level.lower(),
        timeout_graceful_shutdown=5,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
