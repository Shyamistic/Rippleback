"""The policy hook, and the views of a call that hooks see.

This is the interface containment (W07), the monitor (W14) and hold windows (W19) plug into.
`PolicyHook.start(task)` runs under the commit lock before a task's `task_start` is appended; a
refusal means the task is never opened. `PolicyHook.pre(call)` runs before the gateway forwards a
call. `PolicyHook.post(call, result)` runs after the tool server answered, before the result
reaches the agent or the ledger. All three return a `Decision`:

- allow: forward the call, or return the result.
- hold: the call is not executed now and the agent gets a retryable RB_HELD. Routing a held
  effect into the outbox instead is W04 and W19's to add.
- deny: the agent gets the decision's error code, RB_DENIED unless the hook names another one
  (the fence uses RB_FENCED).
- quarantine: the calling agent's tokens are suspended and the call fails with RB_QUARANTINED.

Commit discipline (Theorem 4, plan section 3.6). For a call that is not read-only, `pre`, the
upstream call, `post` and the ledger append all run under the gateway's commit lock. For a
read-only call, `post` and the append run under it. A fence installed under the same lock is
therefore seen by every commit that follows it.

What `post` can still change. For a read-only call, a `post` decision other than allow withholds
the result, and the call's reads are not recorded because the task never received them; this is
how a fenced read fails fast. For any other call the tool server has already committed when `post`
runs, so `post` can withhold the result from the agent but the call's own events are still
recorded. Output checks (fence on tainted tasks, spend caps, invariants) belong in `pre`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final, Literal, Protocol

from .errors import ErrorCode
from .registry import EffectClass, Risk


class Action(StrEnum):
    ALLOW = "allow"
    HOLD = "hold"
    DENY = "deny"
    QUARANTINE = "quarantine"


_SEVERITY: Final = {Action.ALLOW: 0, Action.HOLD: 1, Action.DENY: 2, Action.QUARANTINE: 3}


class Strength(StrEnum):
    HARD = "hard"
    SOFT = "soft"


@dataclass(frozen=True, slots=True)
class Signal:
    """One detector observation; the shape of an `alert` event's `signals` item."""

    detector: str
    strength: Strength
    detail: str = ""
    subject: str | None = None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"detector": self.detector, "strength": self.strength.value}
        if self.detail:
            payload["detail"] = self.detail
        payload["subject"] = self.subject
        return payload


@dataclass(frozen=True, slots=True)
class Decision:
    action: Action = Action.ALLOW
    reason: str = ""
    signals: tuple[Signal, ...] = ()
    error_code: ErrorCode | None = None
    derived_from: tuple[str, ...] = ()
    """For a refusal, the objects whose state decided it (contracts/tools.md section 3): the fence
    names the damage-set members that made the call fenced, an invariant check the versions it
    read. Recorded as the refused call's `tool_result.derived_from`, so the refusal is an input."""
    alerts: tuple[Mapping[str, Any], ...] = ()
    """`alert` event payloads (contracts/events.schema.json) a hook raised for this call. The
    gateway appends them after the call's `tool_result`, in the same group (W14)."""

    @classmethod
    def allow(cls, *signals: Signal) -> Decision:
        return cls(Action.ALLOW, signals=signals)

    @classmethod
    def hold(
        cls,
        reason: str,
        *signals: Signal,
        code: ErrorCode | None = None,
        derived_from: Sequence[str] = (),
    ) -> Decision:
        return cls(Action.HOLD, reason, signals, code, tuple(derived_from))

    @classmethod
    def deny(
        cls,
        reason: str,
        *signals: Signal,
        code: ErrorCode | None = None,
        derived_from: Sequence[str] = (),
    ) -> Decision:
        return cls(Action.DENY, reason, signals, code, tuple(derived_from))

    @classmethod
    def quarantine(
        cls, reason: str, *signals: Signal, derived_from: Sequence[str] = ()
    ) -> Decision:
        return cls(Action.QUARANTINE, reason, signals, None, tuple(derived_from))


ToolEventKind = Literal[
    "read",
    "predicate_read",
    "write",
    "msg_send",
    "msg_deliver",
    "effect_submit",
    "effect_release",
    "spawn",
]
"""`effect_release` only ever comes from the gateway (a third-party call it ran inline)."""
INPUT_KINDS: Final[frozenset[str]] = frozenset({"read", "predicate_read", "msg_deliver"})
OUTPUT_KINDS: Final[frozenset[str]] = frozenset({"write", "msg_send", "effect_submit", "spawn"})


@dataclass(frozen=True, slots=True)
class ToolEvent:
    """One of a call's own events (contracts/tools.md section 8), before the ledger seals it."""

    kind: ToolEventKind
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TaskView:
    """A task the gateway is about to open. `start` sees it before `task_start` is appended, so
    the fence can refuse a task under a tainted configuration (tools.md section 10, rule 1)."""

    task_id: str
    agent_id: str
    role: str
    epoch: int
    config_version: str
    context_id: str
    parent_message: str | None
    redo_of: str | None
    spec_hash: str | None


@dataclass(frozen=True, slots=True)
class CallView:
    """A call as the gateway is about to run it. `arguments` is a read-only copy."""

    call_id: str
    agent_id: str
    role: str
    task_id: str
    epoch: int
    tool: str
    arguments: Mapping[str, Any]
    args_hash: str
    effect_class: EffectClass
    read_only: bool
    risk: Risk
    protocol_version: str
    signals: tuple[Signal, ...] = ()
    config_version: str = ""
    """The configuration the task started under (`task_start.config_version`)."""


@dataclass(frozen=True, slots=True)
class ResultView:
    """What the tool server answered, after capture and before anything is committed.

    `result` is the agent-facing result as JSON, with Rippleback metadata already stripped.
    `derived_from` lists the objects the result depends on (versions, documents, claimed items,
    delivered messages), which is what the fence checks for reads.
    """

    is_error: bool
    error_code: str | None
    events: tuple[ToolEvent, ...]
    derived_from: tuple[str, ...]
    result: Mapping[str, Any]
    result_hash: str
    signals: tuple[Signal, ...] = ()
    outputs: tuple[ToolEvent, ...] = field(init=False)

    def __post_init__(self) -> None:
        outputs = tuple(event for event in self.events if event.kind in OUTPUT_KINDS)
        object.__setattr__(self, "outputs", outputs)


class PolicyHook(Protocol):
    async def start(self, task: TaskView) -> Decision: ...

    async def pre(self, call: CallView) -> Decision: ...

    async def post(self, call: CallView, result: ResultView) -> Decision: ...


class AllowAll:
    """The default hook: every task and call is allowed and nothing is signalled."""

    async def start(self, task: TaskView) -> Decision:
        return Decision()

    async def pre(self, call: CallView) -> Decision:
        return Decision()

    async def post(self, call: CallView, result: ResultView) -> Decision:
        return Decision()


_DEFAULT_CODE: Final = {
    Action.HOLD: ErrorCode.HELD,
    Action.DENY: ErrorCode.DENIED,
    Action.QUARANTINE: ErrorCode.QUARANTINED,
}


def refusal_code(decision: Decision) -> ErrorCode:
    """The error code a refusal gives: the hook's own, else the action's default."""
    return decision.error_code or _DEFAULT_CODE[decision.action]


def combine(decisions: Sequence[Decision]) -> Decision:
    """The most severe decision (the first among equals), carrying every hook's signals and the
    `derived_from` of every refusal, so the record names whatever any refusing hook read."""
    if not decisions:
        return Decision()
    worst = decisions[0]
    for decision in decisions[1:]:
        if _SEVERITY[decision.action] > _SEVERITY[worst.action]:
            worst = decision
    signals = tuple(signal for decision in decisions for signal in decision.signals)
    refusals = [decision for decision in decisions if decision.action is not Action.ALLOW]
    derived = tuple(dict.fromkeys(ref for decision in refusals for ref in decision.derived_from))
    alerts = tuple(alert for decision in decisions for alert in decision.alerts)
    return Decision(worst.action, worst.reason, signals, worst.error_code, derived, alerts)


class PolicyChain:
    """Runs every hook on every call, so each detector observes each call, and combines them."""

    def __init__(self, hooks: Sequence[PolicyHook]) -> None:
        self._hooks = tuple(hooks)

    async def start(self, task: TaskView) -> Decision:
        return combine([await hook.start(task) for hook in self._hooks])

    async def pre(self, call: CallView) -> Decision:
        return combine([await hook.pre(call) for hook in self._hooks])

    async def post(self, call: CallView, result: ResultView) -> Decision:
        return combine([await hook.post(call, result) for hook in self._hooks])
