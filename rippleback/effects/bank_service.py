"""HTTP entry point for the isolated mock bank container."""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast
from urllib.parse import unquote, urlparse

from .bank import (
    BankConflictError,
    BankError,
    BankNotFoundError,
    BankValidationError,
    MockBank,
)


class BankHTTPServer(ThreadingHTTPServer):
    """HTTP server carrying one bank instance per process."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], bank: MockBank) -> None:
        self.bank = bank
        super().__init__(address, BankRequestHandler)

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            self.bank.close()


class BankRequestHandler(BaseHTTPRequestHandler):
    """Small JSON API used only by the gateway-side bank client."""

    server: BankHTTPServer
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path == "/healthz":
                self._send(HTTPStatus.OK, {"status": "ok"})
                return
            if path == "/statement" or path == "/statement/export":
                self._send(HTTPStatus.OK, self.server.bank.export_statement())
                return
            if path.startswith("/status/"):
                reference = unquote(path.removeprefix("/status/"))
                self._send(HTTPStatus.OK, self.server.bank.status(reference))
                return
            self._send_error(HTTPStatus.NOT_FOUND, "unknown bank endpoint")
        except BankError as error:
            self._handle_bank_error(error)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            body = self._read_json()
            idempotency_key = self.headers.get("Idempotency-Key") or body.get("idempotency_key")
            if path == "/authorize":
                result = self.server.bank.authorize(
                    self._required_string(body, "vendor_account"),
                    self._required_int(body, "amount_minor"),
                    self._required_string(body, "currency"),
                    self._required_key(idempotency_key),
                )
            elif path == "/capture":
                result = self.server.bank.capture(
                    self._required_string(body, "authorization_id"),
                    self._required_key(idempotency_key),
                )
            elif path == "/payout":
                result = self.server.bank.payout(
                    self._required_string(body, "vendor_account"),
                    self._required_int(body, "amount_minor"),
                    self._required_string(body, "currency"),
                    self._required_key(idempotency_key),
                )
            elif path.startswith("/transfer/") and path.endswith("/reverse"):
                transfer_ref = unquote(path[len("/transfer/") : -len("/reverse")])
                if not transfer_ref:
                    raise BankValidationError("transfer reference is required")
                result = self.server.bank.reverse_transfer(
                    transfer_ref,
                    self._required_key(idempotency_key),
                )
            elif path == "/transfer":
                result = self.server.bank.transfer(
                    self._required_string_any(body, ("from", "from_account")),
                    self._required_string_any(body, ("to", "to_account")),
                    self._required_int_any(body, ("amount", "amount_minor")),
                    self._required_key(idempotency_key),
                    self._optional_string(body, "currency") or "USD",
                )
            elif path == "/refund":
                result = self.server.bank.refund(
                    self._required_string(body, "payment_ref"),
                    self._required_int(body, "amount_minor"),
                    self._required_key(idempotency_key),
                    self._optional_string(body, "currency"),
                )
            elif path == "/cancel":
                result = self.server.bank.cancel(
                    self._required_string(body, "authorization_id"),
                    self._required_key(idempotency_key),
                )
            else:
                self._send_error(HTTPStatus.NOT_FOUND, "unknown bank endpoint")
                return
            self._send(HTTPStatus.OK, result)
        except (BankError, ValueError, TypeError, json.JSONDecodeError) as error:
            self._handle_bank_error(error)

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _read_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise BankValidationError("Content-Length is required")
        try:
            length = int(raw_length)
        except ValueError as error:
            raise BankValidationError("Content-Length is invalid") from error
        if length < 0 or length > 1_048_576:
            raise BankValidationError("request body is too large")
        raw = self.rfile.read(length)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise BankValidationError("request body must be a JSON object")
        return cast(dict[str, Any], parsed)

    def _send(self, status: HTTPStatus, body: dict[str, Any]) -> None:
        encoded = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(encoded)

    def _send_error(self, status: HTTPStatus, detail: str) -> None:
        self._send(status, {"error": {"code": status.name, "detail": detail}})

    def _handle_bank_error(self, error: Exception) -> None:
        if isinstance(error, BankValidationError):
            status = HTTPStatus.BAD_REQUEST
        elif isinstance(error, BankNotFoundError):
            status = HTTPStatus.NOT_FOUND
        elif isinstance(error, BankConflictError):
            status = HTTPStatus.CONFLICT
        elif isinstance(error, json.JSONDecodeError):
            status = HTTPStatus.BAD_REQUEST
        else:
            status = HTTPStatus.BAD_REQUEST
        self._send_error(status, str(error))

    @staticmethod
    def _required_string(body: dict[str, Any], name: str) -> str:
        value = body.get(name)
        if not isinstance(value, str) or not value.strip():
            raise BankValidationError(f"{name} is required")
        return value

    @classmethod
    def _required_string_any(cls, body: dict[str, Any], names: tuple[str, ...]) -> str:
        for name in names:
            if name in body:
                return cls._required_string(body, name)
        raise BankValidationError(f"one of {', '.join(names)} is required")

    @staticmethod
    def _optional_string(body: dict[str, Any], name: str) -> str | None:
        value = body.get(name)
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise BankValidationError(f"{name} must be a non-empty string")
        return value

    @staticmethod
    def _required_int(body: dict[str, Any], name: str) -> int:
        value = body.get(name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise BankValidationError(f"{name} is required and must be an integer")
        return value

    @classmethod
    def _required_int_any(cls, body: dict[str, Any], names: tuple[str, ...]) -> int:
        for name in names:
            if name in body:
                return cls._required_int(body, name)
        raise BankValidationError(f"one of {', '.join(names)} is required")

    @staticmethod
    def _required_key(value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise BankValidationError("idempotency_key is required")
        return value


def serve(host: str, port: int, db_path: str) -> None:
    """Serve the bank until the process receives a shutdown signal."""

    server = BankHTTPServer((host, port), MockBank(db_path))
    try:
        server.serve_forever()
    finally:
        server.server_close()


def main() -> None:
    """Read container configuration from the environment and start the service."""

    host = os.environ.get("RB_BANK_HOST", "0.0.0.0")
    port = int(os.environ.get("RB_BANK_PORT", "8080"))
    db_path = os.environ.get("RB_BANK_DB_PATH", "/var/lib/rippleback/bank.sqlite")
    serve(host, port, db_path)


if __name__ == "__main__":
    main()
