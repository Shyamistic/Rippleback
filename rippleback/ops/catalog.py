"""Tool specifications: name, fixed description, input schema, annotations and handler.

Descriptions, titles and schema texts are fixed strings written here, never built from ledger or
document content (addendum section 2.4). Annotations follow contract section 2 and decision
OPS-09: observe tools are read-only, three act tools are destructive, three are idempotent, and
no tool claims an open world.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal

import mcp_types as types

from .args import Args
from .backend import OpsBackend
from .envelope import ErrorCode, JsonObject, OpsError, limit_note, quote_id
from .idempotency import IdempotencyCache
from .jobs import BUSY_RETRY_AFTER_SECONDS, QUEUED_RETRY_AFTER_SECONDS, JobQueue, JobWork
from .limits import SpendCap

Handler = Callable[["ToolContext", Args], Awaitable[JsonObject]]

DESTRUCTIVE_TOOLS = frozenset({"rollback_agent", "execute_repair", "reset_demo_data"})
IDEMPOTENT_TOOLS = frozenset({"quarantine_agent", "release_agent", "approve_repair"})


@dataclass
class ToolContext:
    """What a handler may use: the backend, the job queue, the spend cap and idempotency keys."""

    backend: OpsBackend
    jobs: JobQueue
    spend: SpendCap
    idempotency: IdempotencyCache

    def filters(self, tool: str, **values: object) -> dict[str, object]:
        """Filters a cursor is bound to, including the demo world's reset generation."""
        return {"tool": tool, "generation": self.backend.generation(), **values}

    def start_job(self, tool: str, work: JobWork, **extra: object) -> JsonObject:
        """Queue async work and answer at once (contract section 3, decision OPS-06)."""
        job = self.jobs.submit(tool, work)
        if job is None:
            return limit_note(
                "busy",
                "Too many long-running actions are in progress right now; try again shortly.",
                BUSY_RETRY_AFTER_SECONDS,
            )
        if job.status == "queued":
            return {
                "job_id": job.job_id,
                **extra,
                "status": "queued",
                "note": "The job is waiting for a free slot; poll get_job for its progress.",
                "retry_after_seconds": QUEUED_RETRY_AFTER_SECONDS,
            }
        return {"job_id": job.job_id, **extra, "status": "accepted"}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    properties: Mapping[str, JsonObject]
    handler: Handler
    kind: Literal["observe", "act"]
    latency: Literal["sync", "async"] = "sync"
    required: tuple[str, ...] = ()
    spends_llm: bool = False

    @property
    def writes(self) -> bool:
        return self.kind == "act"

    def input_schema(self) -> JsonObject:
        schema: JsonObject = {"type": "object", "properties": dict(self.properties)}
        if self.required:
            schema["required"] = list(self.required)
        return schema

    def annotations(self) -> types.ToolAnnotations:
        if self.kind == "observe":
            return types.ToolAnnotations(
                title=self.title, read_only_hint=True, open_world_hint=False
            )
        return types.ToolAnnotations(
            title=self.title,
            destructive_hint=self.name in DESTRUCTIVE_TOOLS,
            idempotent_hint=True if self.name in IDEMPOTENT_TOOLS else None,
            open_world_hint=False,
        )

    def to_mcp(self) -> types.Tool:
        return types.Tool(
            name=self.name,
            title=self.title,
            description=self.description,
            input_schema=self.input_schema(),
            annotations=self.annotations(),
        )


def text(description: str, **extra: object) -> JsonObject:
    return {"type": "string", "description": description, **extra}


def integer(description: str, **extra: object) -> JsonObject:
    return {"type": "integer", "description": description, **extra}


def boolean(description: str, default: bool) -> JsonObject:
    return {"type": "boolean", "description": description, "default": default}


def text_list(description: str) -> JsonObject:
    return {"type": "array", "items": {"type": "string"}, "description": description}


SESSION: dict[str, JsonObject] = {
    "session_id": text(
        "Leave this out. Everyone shares one demo world; your session comes from the connection "
        "(Mcp-Session-Id, or the X-Rippleback-Session header) and owns what it starts."
    )
}
PAGING: dict[str, JsonObject] = {
    "cursor": text("Leave out for the newest entries; pass next_cursor to get older ones."),
    "limit": integer("How many entries to return, 1 to 100.", minimum=1, maximum=100, default=20),
}
IDEMPOTENCY: dict[str, JsonObject] = {
    "idempotency_key": text(
        "Optional. Repeating the call with the same key returns the first result and does not "
        "act twice."
    )
}


def reject_sessions(args: Args) -> None:
    """Decision OPS-10: per-judge sessions are off, so any session id is unknown."""
    session = args.string("session_id", max_length=200)
    if session is not None:
        raise OpsError(
            ErrorCode.NOT_FOUND,
            f"No session with id {quote_id(session)}. Per-judge sessions are turned off: leave "
            "session_id out and every call acts on the shared demo world.",
        )
