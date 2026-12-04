"""`python -m rippleback.console_api`: serve the console API (and the built console)."""

from __future__ import annotations

import logging
import os
import sys

import uvicorn

from .app import create_app
from .config import ConfigError, ConsoleConfig


def main() -> int:
    try:
        config = ConsoleConfig.from_env(os.environ)
    except ConfigError as error:
        print(f"rippleback.console_api: {error}", file=sys.stderr)
        return 2
    logging.basicConfig(level="INFO", format="%(message)s", stream=sys.stdout)
    uvicorn.run(create_app(config), host=config.host, port=config.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
