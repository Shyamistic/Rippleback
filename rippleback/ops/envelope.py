"""The result and error envelope of contracts/ops_mcp.md section 2.

A successful tool call returns its data object as `structuredContent` and the same JSON as text.
A handled failure returns `{"error": <code>, "message": <plain sentence>, "retryable": <bool>}`
with `isError: true` (decision OPS-05). Error messages are fixed sentences; the only values ever
interpolated into them are identifiers, and those go through `quote_id`, so no ledger or document
text reaches the judge's assistant through an error (addendum section 2.4).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Final

import mcp_types as types

JsonObject = dict[str, Any]


class ErrorCode(StrEnum):
    """The ten codes of contract section 2. Lowercase words, never HTTP statuses."""

    NOT_FOUND = "not_found"
    INVALID_INPUT = "invalid_input"
    BUSY = "busy"
    BACKEND_RESTARTING = "backend_restarting"
    LIMIT_REACHED = "limit_reached"
    FENCED = "fenced"
    HELD = "held"
    QUARANTINED = "quarantined"
    CONFLICT = "conflict"
    UNSUPPORTED = "unsupported"


RETRYABLE: Final = frozenset(
    {ErrorCode.BUSY, ErrorCode.BACKEND_RESTARTING, ErrorCode.LIMIT_REACHED, ErrorCode.FENCED}
)

BACKEND_RESTARTING_MESSAGE: Final = (
    "The demo backend is busy restarting; try again in a few seconds."
)

_SAFE_ID: Final = re.compile(r"^[A-Za-z0-9._:@#/-]{1,96}$")


def quote_id(value: object) -> str:
    """Render a caller-supplied identifier for a message, or a neutral phrase if it is not one."""
    text = str(value)
    if _SAFE_ID.match(text):
        return f"'{text}'"
    return "that id"


class OpsError(Exception):
    """A handled failure that becomes the section 2 error envelope."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool | None = None,
        **extra: object,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = code in RETRYABLE if retryable is None else retryable
        self.extra = dict(extra)

    def payload(self) -> JsonObject:
        return {
            "error": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
            **self.extra,
        }


def backend_restarting() -> OpsError:
    """The answer to any timeout or upstream fault (contract section 2)."""
    return OpsError(ErrorCode.BACKEND_RESTARTING, BACKEND_RESTARTING_MESSAGE)


def not_found(kind: str, value: object, hint: str) -> OpsError:
    return OpsError(ErrorCode.NOT_FOUND, f"No {kind} with id {quote_id(value)}. {hint}")


def invalid_input(message: str) -> OpsError:
    return OpsError(ErrorCode.INVALID_INPUT, message)


def unsupported(message: str) -> OpsError:
    return OpsError(ErrorCode.UNSUPPORTED, message)


def _text(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=False)


def ok_result(data: Mapping[str, Any]) -> types.CallToolResult:
    """A successful call: the data object as structured content and as JSON text."""
    body = dict(data)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=_text(body))],
        structured_content=body,
        is_error=False,
    )


def error_result(error: OpsError) -> types.CallToolResult:
    """A handled failure: the envelope as structured content and as JSON text, `isError` set."""
    body = error.payload()
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=_text(body))],
        structured_content=body,
        is_error=True,
    )


# Gateway codes from contracts/tools.md section 3, translated to plain words (contract section 2).
_GATEWAY_CODES: Final[dict[str, tuple[ErrorCode, str]]] = {
    "RB_FENCED": (
        ErrorCode.FENCED,
        "That record is held while a repair is in progress; it will be readable again shortly.",
    ),
    "RB_CONFLICT": (
        ErrorCode.CONFLICT,
        "Something else changed that item at the same moment; read it again and retry.",
    ),
    "RB_HELD": (
        ErrorCode.HELD,
        "The action was accepted and is waiting out its hold window before it is released.",
    ),
    "RB_QUARANTINED": (
        ErrorCode.QUARANTINED,
        "That agent is quarantined; release it with release_agent before it can act again.",
    ),
    "RB_NOT_FOUND": (ErrorCode.NOT_FOUND, "That item does not exist."),
    "RB_INVALID": (ErrorCode.INVALID_INPUT, "The request was not valid for that action."),
    "RB_UNCLASSIFIED_EFFECT": (
        ErrorCode.HELD,
        "That tool has no effect class yet, so its action is held until an operator classifies it.",
    ),
    "RB_UPSTREAM_UNAVAILABLE": (ErrorCode.BACKEND_RESTARTING, BACKEND_RESTARTING_MESSAGE),
}

_DENIED_BY_CAP: Final = (
    "The shared demo budget or a rate limit stopped this action; try again later."
)
_DENIED_BY_POLICY: Final = (
    "The gateway's business rules refused this action, for example because it would break an "
    "invariant."
)


def translate_gateway_error(code: str, *, spend_cap: bool = False) -> OpsError:
    """Map an `RB_*` gateway code to an ops error. `RB_DENIED` never becomes a permission error."""
    if code == "RB_DENIED":
        if spend_cap:
            return OpsError(ErrorCode.LIMIT_REACHED, _DENIED_BY_CAP)
        return OpsError(ErrorCode.INVALID_INPUT, _DENIED_BY_POLICY)
    mapped = _GATEWAY_CODES.get(code)
    if mapped is None:
        return backend_restarting()
    error_code, message = mapped
    retryable = True if error_code is ErrorCode.CONFLICT else None
    return OpsError(error_code, message, retryable=retryable)


def limit_note(status: str, message: str, retry_after_seconds: int) -> JsonObject:
    """A cap hit on a valid request: a successful result with a plain note (decision OPS-06)."""
    return {"status": status, "note": message, "retry_after_seconds": retry_after_seconds}
