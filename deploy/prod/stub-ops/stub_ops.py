"""Read-only MCP skeleton used before the W29 ops server is available."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast
from urllib.parse import urlsplit

Tool = dict[str, object]


def _schema() -> dict[str, object]:
    return {"type": "object", "properties": {}, "additionalProperties": False}


TOOLS: tuple[Tool, ...] = (
    {
        "name": "list_agents",
        "description": "List the agent network and current containment state.",
        "inputSchema": _schema(),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_action_log",
        "description": "Return recent mediated actions as metadata and hashes.",
        "inputSchema": _schema(),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_system_health",
        "description": "Return the current gateway and agent network health.",
        "inputSchema": _schema(),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_alerts",
        "description": "Return active containment alerts.",
        "inputSchema": _schema(),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "reset_demo_data",
        "description": "Reset the read-only demo skeleton to its known starting state.",
        "inputSchema": _schema(),
        "annotations": {"readOnlyHint": False},
    },
)


class StubOpsHandler(BaseHTTPRequestHandler):
    """Accept every host and origin so proxy transport checks stay authless."""

    protocol_version = "HTTP/1.1"
    server_version = "RipplebackStubOps/0.1"

    def _headers(self) -> None:
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Connection", "close")

    def _send_json(self, payload: Mapping[str, object], status: int = 200) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self._headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _send_empty(self, status: int) -> None:
        self.send_response(status)
        self._headers()
        self.send_header("Content-Length", "0")
        self.end_headers()
        self.close_connection = True

    def _request_json(self) -> dict[str, object]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        if isinstance(decoded, dict):
            return cast(dict[str, object], decoded)
        return {}

    def do_OPTIONS(self) -> None:
        self._send_empty(204)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path in {"/", "/healthz"}:
            self._send_json({"status": "ok", "service": "ops", "mode": "skeleton"})
            return
        self._send_json(
            {"error": "not_found", "message": "The requested path does not exist."}, 404
        )

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path != "/mcp":
            self._send_json(
                {"error": "not_found", "message": "The requested path does not exist."}, 404
            )
            return

        request = self._request_json()
        request_id = request.get("id")
        method = request.get("method")
        if not isinstance(method, str):
            self._send_json(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32700, "message": "Request must include a method."},
                }
            )
            return

        if method.startswith("notifications/"):
            self._send_empty(202)
            return
        if method == "initialize":
            self._send_json(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "rippleback-ops-skeleton", "version": "0.1.0"},
                    },
                }
            )
            return
        if method == "ping":
            self._send_json({"jsonrpc": "2.0", "id": request_id, "result": {}})
            return
        if method == "tools/list":
            self._send_json({"jsonrpc": "2.0", "id": request_id, "result": {"tools": list(TOOLS)}})
            return
        if method == "tools/call":
            self._call_tool(request, request_id)
            return
        self._send_json(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "The requested MCP method is not available."},
            }
        )

    def _call_tool(self, request: Mapping[str, object], request_id: object) -> None:
        raw_params = request.get("params")
        params = cast(Mapping[str, object], raw_params) if isinstance(raw_params, dict) else {}
        name = params.get("name")
        known_names = {tool["name"] for tool in TOOLS}
        if not isinstance(name, str) or name not in known_names:
            self._send_json(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "isError": True,
                        "content": [
                            {"type": "text", "text": "No skeleton tool matches that name."}
                        ],
                    },
                }
            )
            return
        self._send_json(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "isError": False,
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {"ok": True, "tool": name, "mode": "read-only skeleton"},
                                separators=(",", ":"),
                            ),
                        }
                    ],
                },
            }
        )

    def log_message(self, format: str, *args: object) -> None:
        del format, args


class StubOpsServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> None:
    host = os.environ.get("RB_OPS_HOST", "0.0.0.0")
    port = int(os.environ.get("RB_OPS_PORT", "8000"))
    server = StubOpsServer((host, port), StubOpsHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
