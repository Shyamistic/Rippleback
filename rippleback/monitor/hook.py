"""The monitor as the gateway's PolicyHook (plan sections 3.2, 3.5 and 3.6).

`pre` runs the hard rules, the canary check, the scanner on content about to be written and
read-then-deviate, and adds the flags the task's inputs carry. `post` scans what came back, flags
the objects behind each signal, folds the call into the monitor's state, and never holds: the call
has already committed, so output checks belong in `pre` (gateway/policy.py). Every decision with a
signal carries one `alert` event payload, which the gateway appends to the call's group, so alerts
are ledger events and the first one naming a root is the stopwatch's `identified` (D00-28).

Detection is heuristic. Nothing here decides what is repaired; the alert proposes roots.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any, Final

from rippleback.gateway.policy import Action, CallView, Decision, ResultView, Signal, TaskView
from rippleback.gateway.sources import Clock, SystemClock

from .canary import CanaryDetector
from .config import MonitorConfig
from .content import SeenRecord
from .deviate import ReadThenDeviate
from .documents import ScannerDetector
from .fusion import Fusion
from .general import GeneralRules
from .invariants import BusinessRules, RecordFlags
from .model import Alert, AlertAction, Detector, Observation
from .ranking import RootRanker
from .rules import RoleScopeRule, SpendCapRule
from .state import MonitorState

_GATEWAY_ACTION: Final = {
    AlertAction.NONE: Action.ALLOW,
    AlertAction.HOLD: Action.HOLD,
    AlertAction.QUARANTINE: Action.QUARANTINE,
}


class Monitor:
    def __init__(self, config: MonitorConfig | None = None, *, clock: Clock | None = None) -> None:
        self.config = config or MonitorConfig()
        self.clock: Clock = clock or SystemClock()
        self.state = MonitorState(self.config)
        self.fusion = Fusion()
        self.ranker = RootRanker(self.state)
        rules = BusinessRules(self.state, self.clock.now)
        canary, scanner = CanaryDetector(self.state), ScannerDetector()
        self.pre_detectors: tuple[Detector, ...] = (
            RoleScopeRule(self.state),
            SpendCapRule(self.state, self.clock.now),
            rules,
            canary,
            scanner,
            GeneralRules(self.state),
            ReadThenDeviate(self.state),
        )
        self.post_detectors: tuple[Detector, ...] = (canary, scanner, RecordFlags(rules))
        self.alerts: list[Alert] = []
        self._incidents: dict[str, str] = {}
        self._minted = 0
        self.review: Any = None  # the `LlmMonitor` when RB_LLM_MONITOR is on (R14), else unused

    def incident_for(self, key: str) -> str:
        """The incident id for an agent (or another key), minted once."""
        if key not in self._incidents:
            self._minted += 1
            self._incidents[key] = f"incident-{self.config.id_prefix}-{self._minted:04d}"
        return self._incidents[key]

    def forget_agent(self, agent_id: str) -> None:
        """An operator released the agent: the next alert for it opens a new incident (R14)."""
        self._incidents.pop(agent_id, None)

    def prime(self, records: Iterable[SeenRecord]) -> None:
        """Reference data the rules compare against, for example the vendor master at start."""
        self.state.prime(records)

    async def start(self, task: TaskView) -> Decision:
        """Remember the task's role and configuration; the monitor refuses no task start."""
        self.state.start(task.task_id, task.agent_id, task.role, task.config_version)
        return Decision()

    async def pre(self, call: CallView) -> Decision:
        return self.on_pre(call)

    async def post(self, call: CallView, result: ResultView) -> Decision:
        return self.on_post(call, result)

    def on_pre(self, call: CallView) -> Decision:
        event = Observation(call)
        signals = [s for detector in self.pre_detectors for s in detector.observe(event)]
        signals += call.signals
        task = self.state.tasks.get(call.task_id)
        if event.is_output and task is not None:
            signals += [s for flagged in task.flags.values() for s in flagged]
        return self._decide(call, signals, output=event.is_output)

    def on_post(self, call: CallView, result: ResultView) -> Decision:
        if self.review is not None:
            self.review.after_call(call, result)
        event = Observation(call, result)
        signals = [s for detector in self.post_detectors for s in detector.observe(event)]
        signals += result.signals
        self.state.after_call(call, result, self.clock.now())
        task = self.state.task(call)
        for signal in signals:
            # Only the monitor's own detectors flag inputs; the gateway's capture signals
            # describe a tool server's metadata, not the content the task received.
            if signal.subject and signal.detector.startswith("monitor."):
                task.flags.setdefault(signal.subject, []).append(signal)
                if signal.subject not in task.inputs:
                    task.inputs.append(signal.subject)
                self.state.flag(signal.subject, signal)
        return self._decide(call, signals, output=False)

    def _decide(self, call: CallView, signals: list[Signal], *, output: bool) -> Decision:
        unique = tuple(dict.fromkeys(signals))
        if not unique:
            return Decision()
        action = self.fusion.decide(unique, output=output)
        incident = None
        if action is AlertAction.QUARANTINE:
            incident = self.incident_for(call.agent_id)
        alert_id = f"alert-{self.config.id_prefix}-{len(self.alerts) + 1:06d}"
        alert = Alert(alert_id, call.agent_id, call.task_id, call.tool, unique, action, incident)
        alert = replace(alert, root_candidates=tuple(self.ranker.rank(alert)))
        self.alerts.append(alert)
        alerts = (alert.to_payload(),)
        if action is AlertAction.NONE:
            return Decision(Action.ALLOW, "", unique, None, (), alerts)
        # The reason reaches the agent, so it names the alert and not the detectors: a
        # compromised agent must not learn which records are canaries.
        verb = "held" if action is AlertAction.HOLD else "quarantined"
        reason = f"{verb} by the monitor ({alert_id})"
        derived = tuple(dict.fromkeys(s.subject for s in unique if s.subject))
        return Decision(_GATEWAY_ACTION[action], reason, unique, None, derived, alerts)
