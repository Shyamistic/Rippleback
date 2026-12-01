"""Containment as the gateway's policy hook: the ladder and the fence predicate on every call.

The gateway runs `pre` under the commit lock for every call that is not read-only, and `post`
under it for every call (rippleback/gateway/policy.py). The fence uses exactly that:

- rule 2, in `pre`: a call that can commit an output is refused when its task already has a
  tainted input, before the tool server runs, so nothing is committed, sent, submitted or
  started. A write or delete whose `base_version` is in C is refused the same way, because the
  store would read that base and the new version would inherit from it (R3(c)).
- rule 1, in `post`: a call whose result would give its task a tainted input of any kind is
  refused and the result withheld. For a read-only call the reads are not recorded; the refusal's
  `tool_result` names the causes in `derived_from`, and the task joins C.

A refused call returns RB_FENCED, which is retryable: the agent waits and is served the repaired
state after release, never a stale or guessed value.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from rippleback.closure import MalformedEventError, ObjRef
from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.policy import (
    INPUT_KINDS,
    CallView,
    Decision,
    ResultView,
    Signal,
    Strength,
    TaskView,
    combine,
)

from .taint import tool_event_input

if TYPE_CHECKING:
    from .service import Containment

logger = logging.getLogger(__name__)

DETECTOR = "contain.fence"
_BASE_TOOLS = frozenset({"store.write", "store.delete"})
FENCED_OUTPUT = (
    "this task used data that is part of an open incident, so its changes are held until the "
    "repair finishes; retry later"
)
FENCED_INPUT = (
    "that data is held while a repair is in progress; it will be readable again shortly; "
    "retry later"
)


class ContainmentPolicy:
    def __init__(self, containment: Containment, inbox_queue: Callable[[str], str]) -> None:
        self._c = containment
        self._inbox_queue = inbox_queue

    async def start(self, task: TaskView) -> Decision:
        return self._c.check_start(task.agent_id, task.config_version, task.epoch)

    async def pre(self, call: CallView) -> Decision:
        c = self._c
        fences = c.fences.open_fences()
        if call.epoch > 0:
            # A task of a repair epoch reruns the work of a quarantined or frozen agent, so neither
            # the suspension nor the ladder applies to it. The fence does not either (D00-38).
            return Decision()
        suspended = c.core.tokens.is_suspended(call.agent_id)
        if c.ladder.idle and not fences and not suspended and not c.any_quarantined():
            return Decision()
        if suspended:
            return Decision.quarantine(f"agent {call.agent_id} is quarantined")
        decisions: list[Decision] = []
        held = c.ladder.held_reason(
            task_id=call.task_id,
            agent_id=call.agent_id,
            tool=call.tool,
            effect_class=call.effect_class.value,
            read_only=call.read_only,
        )
        if held is not None:
            decisions.append(Decision.hold(held))
        inbox_of = self._held_inbox(call)
        if inbox_of is not None:
            decisions.append(Decision.hold(f"the inbox of quarantined agent {inbox_of} is held"))
        if not call.read_only:
            decisions.append(self._fence_outputs(call))
        return combine(decisions)

    async def post(self, call: CallView, result: ResultView) -> Decision:
        c = self._c
        if call.epoch > 0:
            return Decision()
        if c.core.tokens.is_suspended(call.agent_id):
            return Decision.quarantine(f"agent {call.agent_id} is quarantined")
        if c.ladder.halted:
            return Decision.hold("the system is halted at a safe point; an operator must resume it")
        fences = [fence for fence in c.fences.open_fences() if fence.applies_to(call.epoch)]
        if not fences:
            return Decision()
        inputs = []
        for event in result.events:
            if event.kind not in INPUT_KINDS:
                continue
            try:
                inp = tool_event_input(event.kind, event.payload, call.task_id, call.agent_id)
            except MalformedEventError:
                logger.error("unreadable input event", extra={"call_id": call.call_id})
                return Decision.deny(
                    "the call's inputs could not be checked", code=ErrorCode.FENCED
                )
            if inp is not None:
                inputs.append(inp)
        causes: list[ObjRef] = []
        for fence in fences:
            found = [ref for inp in inputs for ref in fence.index.input_causes(inp)]
            found += [ref for ref in result.derived_from if ref in fence.index.members]
            if not found:
                continue
            causes += found
            if result.outputs and not call.read_only:
                # The tool server committed outputs in the same call as a tainted input. pre
                # refuses every such call the contract tools can make; recompute to be safe.
                logger.critical(
                    "tainted input and outputs in one call", extra={"call": call.call_id}
                )
                fence.regrow = True
            c.fences.join(fence, call.task_id, call.agent_id, found)
        if not causes:
            return Decision()
        signal = Signal(DETECTOR, Strength.SOFT, "fenced input", f"task:{call.task_id}")
        return Decision.deny(
            FENCED_INPUT, signal, code=ErrorCode.FENCED, derived_from=tuple(dict.fromkeys(causes))
        )

    def _fence_outputs(self, call: CallView) -> Decision:
        """Rule 2, and a write on a tainted base, for a call that can commit an output."""
        causes: list[ObjRef] = []
        for fence in self._c.fences.open_fences():
            if not fence.applies_to(call.epoch):
                continue
            task = fence.index.task_causes(call.task_id)
            if task:
                causes += task
                continue
            base = call.arguments.get("base_version") if call.tool in _BASE_TOOLS else None
            if isinstance(base, str) and base in fence.index.members:
                causes.append(base)
                self._c.fences.join(fence, call.task_id, call.agent_id, (base,))
        if not causes:
            return Decision()
        signal = Signal(DETECTOR, Strength.SOFT, "fenced output", f"task:{call.task_id}")
        return Decision.deny(
            FENCED_OUTPUT, signal, code=ErrorCode.FENCED, derived_from=tuple(dict.fromkeys(causes))
        )

    def _held_inbox(self, call: CallView) -> str | None:
        """A claim from a quarantined agent's inbox waits until the agent is released."""
        if call.tool != "queue.claim":
            return None
        queue = call.arguments.get("queue")
        for agent_id in self._c.quarantined_agents():
            if queue == self._inbox_queue(agent_id):
                return agent_id
        return None
