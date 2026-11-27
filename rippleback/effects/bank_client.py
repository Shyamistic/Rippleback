"""Gateway-side client for the isolated mock-bank HTTP service."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast


class BankClientError(Exception):
    """The bank client could not complete a request."""


class BankClientConflict(BankClientError):
    """The bank rejected a request because of state or idempotency conflict."""


class BankClientNotFound(BankClientError):
    """The bank reference does not exist."""


class HttpTransport(Protocol):
    """Minimal transport seam for client tests and alternate HTTP stacks."""

    def request(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> tuple[int, bytes]:
        """Perform one HTTP request and return status and response bytes."""


@dataclass(frozen=True)
class UrllibTransport:
    """Default standard-library HTTP transport."""

    def request(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> tuple[int, bytes]:
        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as error:
            return int(error.code), error.read()
        except urllib.error.URLError as error:
            raise BankClientError(f"bank request failed: {error.reason}") from error


@dataclass
class BankClient:
    """Typed client for the bank endpoints used by the outbox."""

    base_url: str
    timeout: float = 5.0
    transport: HttpTransport | None = None

    def authorize(
        self,
        vendor_account: str,
        amount_minor: int,
        currency: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self._post(
            "/authorize",
            {
                "vendor_account": vendor_account,
                "amount_minor": amount_minor,
                "currency": currency,
            },
            idempotency_key,
        )

    def capture(self, authorization_id: str, idempotency_key: str) -> dict[str, Any]:
        return self._post(
            "/capture",
            {"authorization_id": authorization_id},
            idempotency_key,
        )

    def payout(
        self,
        vendor_account: str,
        amount_minor: int,
        currency: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Submit a single payout; the service performs authorize then capture atomically."""

        return self._post(
            "/payout",
            {
                "vendor_account": vendor_account,
                "amount_minor": amount_minor,
                "currency": currency,
            },
            idempotency_key,
        )

    def transfer(
        self,
        from_account: str,
        to_account: str,
        amount_minor: int,
        idempotency_key: str,
        currency: str = "USD",
    ) -> dict[str, Any]:
        """Submit the compensable account transfer described by the effect contract."""

        return self._post(
            "/transfer",
            {
                "from": from_account,
                "to": to_account,
                "amount": amount_minor,
                "currency": currency,
            },
            idempotency_key,
        )

    def reverse_transfer(self, transfer_ref: str, idempotency_key: str) -> dict[str, Any]:
        """Submit the reversal transfer for a settled transfer."""

        return self._post(
            "/transfer/" + urllib.parse.quote(transfer_ref, safe="") + "/reverse",
            {},
            idempotency_key,
        )

    def refund(
        self,
        payment_ref: str,
        amount_minor: int,
        idempotency_key: str,
        currency: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"payment_ref": payment_ref, "amount_minor": amount_minor}
        if currency is not None:
            body["currency"] = currency
        return self._post("/refund", body, idempotency_key)

    def cancel(self, authorization_id: str, idempotency_key: str) -> dict[str, Any]:
        return self._post("/cancel", {"authorization_id": authorization_id}, idempotency_key)

    def status(self, reference: str) -> dict[str, Any]:
        return self._get(f"/status/{urllib.parse.quote(reference, safe='')}")

    def statement(self) -> dict[str, Any]:
        return self._get("/statement")

    def export_statement(self) -> dict[str, Any]:
        """Alias matching the bank's statement-export operation."""

        return self.statement()

    def _post(
        self,
        path: str,
        body: Mapping[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        self._validate_key(idempotency_key)
        encoded = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
        status, raw = self._transport().request(
            "POST",
            self._url(path),
            encoded,
            {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Idempotency-Key": idempotency_key,
            },
            self.timeout,
        )
        return self._decode(status, raw)

    def _get(self, path: str) -> dict[str, Any]:
        status, raw = self._transport().request(
            "GET",
            self._url(path),
            None,
            {"Accept": "application/json"},
            self.timeout,
        )
        return self._decode(status, raw)

    def _transport(self) -> HttpTransport:
        return self.transport or UrllibTransport()

    def _url(self, path: str) -> str:
        return self.base_url.rstrip("/") + path

    @staticmethod
    def _validate_key(idempotency_key: str) -> None:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("idempotency_key is required")

    @staticmethod
    def _decode(status: int, raw: bytes) -> dict[str, Any]:
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise BankClientError("bank returned invalid JSON") from error
        if not isinstance(parsed, dict):
            raise BankClientError("bank returned a non-object JSON response")
        body = cast(dict[str, Any], parsed)
        if status >= 400:
            detail = body.get("error", {}).get("detail", "bank request rejected")
            if status == 404:
                raise BankClientNotFound(str(detail))
            if status == 409:
                raise BankClientConflict(str(detail))
            raise BankClientError(str(detail))
        return body
