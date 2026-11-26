"""Task-scoped state passed to a scripted agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .client import GatewaySession


@dataclass
class TaskContext:
    """A fresh context with no state shared with another task."""

    task_id: str
    role: str
    context_id: str
    gateway: GatewaySession

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.gateway.call(tool, arguments)
