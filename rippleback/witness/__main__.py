"""Run the witness: `python -m rippleback.witness`.

Environment: RB_WITNESS_PG_DSN (a role with SELECT on public.events only), RB_GATEWAY_ID (the
gateway whose ledger this is), RB_WITNESS_DIR (key and checkpoints; default /var/lib/witness),
RB_WITNESS_INTERVAL (seconds between looks; default 5), RB_WITNESS_PORT (default 8090).

HTTP: GET /pubkey (the base64 raw key), GET /checkpoints[?gateway_id=] (JSON lines, the format of
`rb-verify --witness`), GET /health, POST /observe (look at the ledger now).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .core import Witness, load_or_create_key
from .source import PostgresSource

logger = logging.getLogger("rippleback.witness")


def make_handler(witness: Witness) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if url.path == "/pubkey":
                self._send(200, (witness.public_key + "\n").encode(), "text/plain")
            elif url.path == "/checkpoints":
                wanted = parse_qs(url.query).get("gateway_id", [None])[0]
                lines = [json.dumps(x, sort_keys=True) for x in witness.checkpoints(wanted)]
                self._send(200, ("\n".join(lines) + ("\n" if lines else "")).encode())
            elif url.path == "/health":
                self._send(200, json.dumps(witness.status.as_json()).encode())
            else:
                self._send(404, b'{"error": "not found"}')

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/observe":
                self._send(404, b'{"error": "not found"}')
                return
            made = witness.observe()
            self._send(200, json.dumps({"checkpoint": made, **witness.status.as_json()}).encode())

        def log_message(self, format: str, *args: object) -> None:
            logger.debug(format, *args)

    return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    directory = Path(os.environ.get("RB_WITNESS_DIR", "/var/lib/witness"))
    witness = Witness(
        PostgresSource(os.environ["RB_WITNESS_PG_DSN"]),
        load_or_create_key(directory / "witness.key"),
        os.environ["RB_GATEWAY_ID"],
        directory / "checkpoints.jsonl",
    )
    interval = float(os.environ.get("RB_WITNESS_INTERVAL", "5"))
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                made = witness.observe()
                if made is not None:
                    logger.info("checkpoint %s at seq %s", made["checkpoint_id"], made["seq"])
                if witness.status.alarm:
                    logger.error("ALARM, no more checkpoints: %s", witness.status.alarm)
            except Exception:
                logger.exception("could not read the ledger")
            stop.wait(interval)

    threading.Thread(target=loop, daemon=True).start()
    port = int(os.environ.get("RB_WITNESS_PORT", "8090"))
    logger.info("witness key %s on port %s", witness.public_key, port)
    ThreadingHTTPServer(("0.0.0.0", port), make_handler(witness)).serve_forever()


if __name__ == "__main__":
    main()
