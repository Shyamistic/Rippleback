"""Containment: the ladder of plan section 3.6 and the fence of contracts/tools.md section 10 (W07).

Hold one action, quarantine one agent, freeze one capability, halt at a safe point, and the fence:
under the gateway's commit lock, refuse every tainted input of any kind and every output of a task
that already has a tainted input, with the closure cut off at the install position (Theorem 4).
"""

from rippleback.contain.fence import Fence, FenceError, FenceManager
from rippleback.contain.ladder import Capability, Hold, Ladder
from rippleback.contain.policy import ContainmentPolicy
from rippleback.contain.rooted import agent_roots, agent_tasks, closure_for_agent
from rippleback.contain.service import AgentOutcome, Containment, ReleaseRefused, default_inbox
from rippleback.contain.taint import TaintIndex, tool_event_input

__all__: list[str] = [
    "AgentOutcome",
    "Capability",
    "Containment",
    "ContainmentPolicy",
    "Fence",
    "FenceError",
    "FenceManager",
    "Hold",
    "Ladder",
    "ReleaseRefused",
    "TaintIndex",
    "agent_roots",
    "agent_tasks",
    "closure_for_agent",
    "default_inbox",
    "tool_event_input",
]
