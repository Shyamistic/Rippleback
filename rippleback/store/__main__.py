"""Run the store tool server: ``python -m rippleback.store --backend postgres --port 8090``."""

from __future__ import annotations

import argparse
import os
import sys

from .mcp import StoreServer
from .postgres import PostgresStore
from .server import Store


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--backend", choices=["memory", "postgres"], default="memory")
    parser.add_argument("--dsn", default=os.environ.get("RB_STORE_DSN"), help="or RB_STORE_DSN")
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="turn DNS-rebinding protection on for this Host value (repeatable)",
    )
    args = parser.parse_args()
    if args.backend == "postgres" and not args.dsn:
        parser.error("--backend postgres needs --dsn or RB_STORE_DSN")
    store: Store = PostgresStore(args.dsn) if args.backend == "postgres" else Store()
    server = StoreServer(store, allowed_hosts=args.allowed_host or None)
    loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
    uvicorn.run(
        server.app, host=args.host, port=args.port, loop=loop, log_level="warning", access_log=False
    )


if __name__ == "__main__":
    main()
