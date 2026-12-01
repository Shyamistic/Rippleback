"""Agent runtime and the eight finance agents (W05, W16).

A fresh context per task, no credentials, no route to anything but the gateway (and the LLM proxy,
with the task's own token). Scripted, L1 and L2 modes live here; the scored finale run uses L1.
"""

# The runtime package imports the agents, and the agents import the runtime's task context. Loading
# the runtime first, here, makes `import agents.<any module>` work in either order.
from . import runtime as runtime

__all__: list[str] = []
