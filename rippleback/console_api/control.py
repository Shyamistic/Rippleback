"""A small client for the gateway control API (`rippleback/gateway/CONTROL_API.md`)."""

from __future__ import annotations

from typing import Any, Final

import httpx2

__all__ = ["PREFIX", "ConsoleError", "ControlClient"]

PREFIX: Final = "/control/v1"


class ConsoleError(Exception):
    """An error the console API answers with `{"error": {"code", "message"}}` (console_api.md)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class ControlClient:
    """GET and POST against the control API; anything but a 2xx answer becomes a `ConsoleError`."""

    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._client = client

    async def get(self, path: str, **params: Any) -> Any:  # noqa: ANN401
        query = {k: v for k, v in params.items() if v is not None}
        return await self._call("GET", path, params=query)

    async def post(self, path: str, body: dict[str, Any] | None = None) -> Any:  # noqa: ANN401
        return await self._call("POST", path, json=body or {})

    async def status(self, path: str) -> tuple[int, Any]:
        """The raw status and body, for a caller that treats 404 as an answer."""
        try:
            response = await self._client.get(f"{PREFIX}{path}")
        except httpx2.HTTPError as error:
            raise _unreachable(error) from None
        return response.status_code, _body(response)

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:  # noqa: ANN401
        try:
            response = await self._client.request(method, f"{PREFIX}{path}", **kwargs)
        except httpx2.HTTPError as error:
            raise _unreachable(error) from None
        body = _body(response)
        if response.status_code < 400:
            return body
        named = body.get("error") if isinstance(body, dict) else None
        code = str(named if isinstance(named, str) else "control_error")
        message = str(body.get("message", "")) if isinstance(body, dict) else ""
        if response.status_code >= 500 or response.status_code in (401, 403):
            raise ConsoleError(502, "CONTROL_API_ERROR", message or "the control API failed")
        status = 404 if response.status_code == 404 else 409 if response.status_code == 409 else 400
        raise ConsoleError(status, code.upper(), message or code)


def _body(response: httpx2.Response) -> Any:  # noqa: ANN401
    try:
        return response.json()
    except ValueError:
        return {}


def _unreachable(error: Exception) -> ConsoleError:
    return ConsoleError(502, "CONTROL_API_UNAVAILABLE", f"the control API did not answer: {error}")
