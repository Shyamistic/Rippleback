"""The task context of the eight-agent network, and the binding that creates it.

`agents.runtime.TaskContext` is what the runtime hands an agent. The network adds what its agents
need on top: the mode, the model handle, the payload reporter, the plan step the task works on, and
the sealed prompt for the orchestrator. `Bound` wraps any agent so the runtime (the W05 runner, the
task runtime of R2a, or the intake runtime here) needs no change: it passes its own context in and
`Bound` extends it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from rippleback.llmproxy.client import ProxyClient

from .llm import AgentModel, PayloadReporter, task_token
from .modes import Mode, mode_from_env, uses_model
from .runtime.task import TaskContext


class Agent(Protocol):
    """Anything the runtimes can run in a task: `run` gets the task context and returns a result."""

    async def run(self, context: TaskContext) -> dict[str, Any]: ...


STATE_CHANGING_TOOLS = frozenset(
    {
        "store.write",
        "store.create",
        "store.delete",
        "queue.complete",
        "memory.put",
        "msg.send",
        "task.spawn",
        "bank.payout",
        "bank.transfer",
        "bank.refund",
        "mail.send",
        "report.publish",
    }
)


@dataclass
class NetworkContext(TaskContext):
    mode: Mode = Mode.SCRIPTED
    step_key: str | None = None
    prompt: str | None = None
    model: AgentModel | None = None
    reporter: PayloadReporter | None = None
    wrote: bool = False
    """True once the task has called a tool that changes state (set before the call is made)."""

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool in STATE_CHANGING_TOOLS:
            self.wrote = True
        result = await self.gateway.call(tool, arguments)
        if self.reporter is not None:
            self.reporter.add(result)
        return result

    @classmethod
    def of(cls, base: TaskContext, **extra: object) -> NetworkContext:
        return cls(base.task_id, base.role, base.context_id, base.gateway, **extra)


def as_network(context: TaskContext) -> NetworkContext:
    """The network view of whatever context a runtime passed in (scripted when it is plain)."""
    return context if isinstance(context, NetworkContext) else NetworkContext.of(context)


@dataclass(frozen=True)
class NetworkSettings:
    """How a process runs its agents: the mode and where the proxy is."""

    mode: Mode = Mode.SCRIPTED
    proxy_url: str | None = None
    report_payloads: bool = True
    """Whether the agent reports what it was given to the proxy. The gateway reports it too, so
    this is a cross-check; `RB_AGENT_REPORT_PAYLOADS=0` turns it off."""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> NetworkSettings:
        source = os.environ if env is None else env
        return cls(
            mode_from_env(source),
            source.get("RB_LLMPROXY_URL") or None,
            source.get("RB_AGENT_REPORT_PAYLOADS", "1").strip() != "0",
        )


class Bound:
    """An agent with the network's settings applied for one task.

    `step_key` names the plan step the task works on (None: the task claims from its queue).
    `prompt` is the sealed prompt, for the orchestrator.
    """

    def __init__(
        self,
        agent: Agent,
        settings: NetworkSettings,
        *,
        step_key: str | None = None,
        prompt: str | None = None,
    ) -> None:
        self.agent = agent
        self.settings = settings
        self.step_key = step_key
        self.prompt = prompt

    async def run(self, context: TaskContext) -> dict[str, Any]:
        token = task_token(context)
        client = (
            ProxyClient(self.settings.proxy_url, token)
            if self.settings.proxy_url and token
            else None
        )
        reporter = PayloadReporter(client if self.settings.report_payloads else None)
        role = str(getattr(self.agent, "role", context.role))
        model = (
            AgentModel(client, reporter)
            if client is not None and uses_model(self.settings.mode, role)
            else None
        )
        networked = NetworkContext.of(
            context,
            mode=self.settings.mode,
            step_key=self.step_key,
            prompt=self.prompt,
            model=model,
            reporter=reporter,
        )
        if self.prompt is not None:
            reporter.add(self.prompt)
        try:
            return await self.agent.run(networked)
        finally:
            try:
                await reporter.flush()
            finally:
                if client is not None:
                    await client.aclose()
