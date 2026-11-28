"""The damage set rooted at one agent: the entry point `rollback_agent` uses (ops_mcp.md section 5).

Undoing only an agent's own writes leaves the work healthy agents built on them wrong. Rooting the
closure at the agent's tasks instead makes every output of those tasks tainted (rule R5(a), task
roots) and follows the damage downstream through every other agent's reads, messages, predicate
reads and effects.
"""

from __future__ import annotations

from rippleback.closure import ClosureView, DamageSet, ObjRef, closure


def agent_tasks(view: ClosureView, agent_id: str, *, since_seq: int | None = None) -> list[str]:
    """The agent's tasks in the view, in order of their first event at or after `since_seq`."""
    seen: dict[str, None] = {}
    for event in view.events_in_seq_order():
        if event.agent_id != agent_id or event.task_id is None:
            continue
        if since_seq is not None and event.seq < since_seq:
            continue
        seen.setdefault(event.task_id, None)
    return list(seen)


def agent_roots(view: ClosureView, agent_id: str, *, since_seq: int | None = None) -> list[ObjRef]:
    """Task roots for every task of the agent (optionally only tasks active since `since_seq`)."""
    return [f"task:{task_id}" for task_id in agent_tasks(view, agent_id, since_seq=since_seq)]


def closure_for_agent(
    view: ClosureView, agent_id: str, *, since_seq: int | None = None
) -> DamageSet:
    """C(X) with X the agent's tasks. Empty when the agent has done nothing in the view."""
    return closure(agent_roots(view, agent_id, since_seq=since_seq), view)
