"""Tool error codes (contracts/tools.md section 3) and the error envelope agents receive.

An error result is an MCP `CallToolResult` with `isError: true`. Its structured content, repeated as
JSON text for clients that only read `content`, is

    {"error": "<code>", "message": "<text>", "retryable": <bool>, ...extra fields}

Tool servers use the same envelope, which is how the gateway reads their error code.
"""

from __future__ import annotations

import json
import re
from enum import StrEnum

import mcp_types as types


class ErrorCode(StrEnum):
    FENCED = "RB_FENCED"
    CONFLICT = "RB_CONFLICT"
    DENIED = "RB_DENIED"
    HELD = "RB_HELD"
    QUARANTINED = "RB_QUARANTINED"
    NOT_FOUND = "RB_NOT_FOUND"
    INVALID = "RB_INVALID"
    UNCLASSIFIED_EFFECT = "RB_UNCLASSIFIED_EFFECT"
    # Not in tools.md: the tool server did not answer, so the outcome of the call is unknown.
    # Raised with the contract owner (NOTES.md, W03 entry).
    UPSTREAM_UNAVAILABLE = "RB_UPSTREAM_UNAVAILABLE"


RETRYABLE: frozenset[ErrorCode] = frozenset(
    {ErrorCode.FENCED, ErrorCode.CONFLICT, ErrorCode.HELD, ErrorCode.UPSTREAM_UNAVAILABLE}
)

_CODE_PATTERN = re.compile(r"^RB_[A-Z_]{1,64}$")


def error_payload(code: ErrorCode, message: str, **extra: object) -> dict[str, object]:
    """The structured error body."""
    return {"error": code.value, "message": message, "retryable": code in RETRYABLE, **extra}


def error_result(code: ErrorCode, message: str, **extra: object) -> types.CallToolResult:
    """An `isError` tool result carrying `error_payload` as structured content and as text."""
    payload = error_payload(code, message, **extra)
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structured_content=payload,
        is_error=True,
    )


def error_code_of(result: types.CallToolResult) -> str | None:
    """The `RB_*` code of an error result, or None when the result carries none."""
    if not result.is_error or not isinstance(result.structured_content, dict):
        return None
    code = result.structured_content.get("error")
    if isinstance(code, str) and _CODE_PATTERN.match(code):
        return code
    return None
