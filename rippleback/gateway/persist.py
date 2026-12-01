"""What a gateway restart must not lose: the containment ladder and the quarantined agents.

The ledger already holds the fences (`fence` events; `FenceManager.restore` rebuilds them) and the
chain. Two pieces of containment state were only in memory: the ladder (holds, freezes, the
safe-point halt) and which agents are quarantined, which is the token service's suspended set.
`ContainmentStore` writes both to one row of PostgreSQL after each change and reads it at start.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

import psycopg

from rippleback.contain.ladder import Capability, Hold

if TYPE_CHECKING:
    from .core import GatewayCore

logger = logging.getLogger(__name__)

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS public.rb_gateway_state "
    "(name TEXT PRIMARY KEY, value JSONB NOT NULL)"
)
NAME = "containment"


class ContainmentStore:
    def __init__(self, dsn: str, core: GatewayCore) -> None:
        self._dsn, self._core = dsn, core
        with psycopg.connect(dsn, autocommit=True) as connection:
            connection.execute(SCHEMA)

    def snapshot(self) -> dict[str, Any]:
        ladder = self._core.containment.ladder
        return {
            "halted": ladder.halted,
            "holds": sorted([h.task_id, h.tool] for h in ladder.holds),
            "frozen": sorted([c.tool, c.effect_class, c.agent_id] for c in ladder.frozen),
            "suspended": sorted(self._core.tokens._suspended),
        }

    def save(self) -> None:
        """Write the state now. A failure is logged: the call that changed it already succeeded."""
        try:
            with psycopg.connect(self._dsn, autocommit=True) as connection:
                connection.execute(
                    "INSERT INTO public.rb_gateway_state VALUES (%s, %s) "
                    "ON CONFLICT (name) DO UPDATE SET value = EXCLUDED.value",
                    (NAME, json.dumps(self.snapshot())),
                )
        except psycopg.Error:
            logger.exception("containment state not saved")

    def restore(self) -> dict[str, Any] | None:
        """Read the saved state back into the ladder and the token service."""
        with psycopg.connect(self._dsn, autocommit=True) as connection:
            row = connection.execute(
                "SELECT value FROM public.rb_gateway_state WHERE name = %s", (NAME,)
            ).fetchone()
        if row is None:
            return None
        state: dict[str, Any] = dict(row[0])
        ladder = self._core.containment.ladder
        ladder.halted = bool(state.get("halted"))
        ladder.holds = {Hold(task, tool) for task, tool in state.get("holds", [])}
        ladder.frozen = {Capability(tool, klass, agent) for tool, klass, agent in state["frozen"]}
        for agent_id in state.get("suspended", []):
            self._core.tokens._suspended.add(agent_id)
            self._core._agent(agent_id, "unknown")
        logger.warning("containment restored", extra=state)
        return state

    def attach(self) -> None:
        """Save after every change from now on."""
        self._core.containment.ladder.on_change = self.save
        self._core.tokens.on_suspension_change = self.save
