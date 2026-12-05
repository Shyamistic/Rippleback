"""Root ranking (plan section 3.5): propose RootCandidates for the closure.

Backward from the alerted task through the provenance the monitor recorded: first the objects the
alert's own signals name, then flagged ancestors, then external inputs the alerted task read
(documents, messages, configuration, versions no observed task wrote), scored by flag strength,
depth and recency. No model is consulted. A candidate is `auto` (selectable without an operator)
when it carries a hard signal, a scanner hit or a changed configuration.
"""

from __future__ import annotations

from collections import deque
from typing import Protocol

from rippleback.gateway.policy import Signal, Strength

from .documents import SCANNER
from .invariants import DUPLICATE, INVARIANT
from .model import Alert, RootCandidate, is_ref
from .state import MonitorState

_MAX_DEPTH = 3
_DECAY = 0.75
_EXTERNAL = ("document:", "message:", "config:", "queue_item:")
_VIOLATION = frozenset({INVARIANT, DUPLICATE})
"""Detectors whose hard signal says a business invariant was broken."""


class OfferFn(Protocol):
    def __call__(self, ref: str, score: float, basis: str, auto: bool = False) -> None: ...


def _flag_score(signals: list[Signal]) -> float:
    return 0.9 if any(s.strength is Strength.HARD for s in signals) else 0.7


def _auto(signals: list[Signal]) -> bool:
    return any(s.strength is Strength.HARD or s.detector == SCANNER for s in signals)


class RootRanker:
    def __init__(self, state: MonitorState) -> None:
        self.state = state

    def rank(self, alert: Alert) -> list[RootCandidate]:
        found: dict[str, RootCandidate] = {}

        def offer(ref: str, score: float, basis: str, auto: bool = False) -> None:
            current = found.get(ref)
            if is_ref(ref) and (current is None or score > current.score):
                found[ref] = RootCandidate(ref, score, basis[:200], auto)

        for signal in alert.signals:
            if signal.subject:
                strong = signal.strength is Strength.HARD
                offer(
                    signal.subject,
                    1.0 if strong else 0.8,
                    f"{signal.detector}: {signal.detail}",
                    _auto([signal]),
                )
        self._violations(alert, offer)
        self._walk(alert.task_id, offer)
        offer(f"task:{alert.task_id}", 0.05, "the alerted task")
        ordered = sorted(found.values(), key=lambda c: -c.score)
        return ordered[: self.state.config.max_root_candidates]

    def _violations(self, alert: Alert, offer: OfferFn) -> None:
        """An alert raised by a broken invariant proposes the task that wrote the violating
        record, the task that submitted the violating effect, and the first tainted input of each.
        General: it uses only the signals, the writer index and the task provenance the monitor
        recorded, never the name of a fault."""
        broken = [
            s for s in alert.signals if s.detector in _VIOLATION and s.strength is Strength.HARD
        ]
        if not broken:
            return
        names = ", ".join(sorted({s.detector for s in broken}))
        writers = dict.fromkeys(
            w for s in broken if s.subject and (w := self.state.writer.get(s.subject))
        )
        for writer in writers:
            basis = f"wrote the record that breaks an invariant ({names})"
            offer(f"task:{writer}", 0.95, basis, True)
            self._first_tainted(writer, 0.9, f"first tainted input of task {writer}", offer)
            self._walk(writer, offer)
        offer(
            f"task:{alert.task_id}",
            0.6,
            f"submitted the call that breaks an invariant ({names})",
            True,
        )
        self._first_tainted(
            alert.task_id, 0.55, f"first tainted input of task {alert.task_id}", offer
        )

    def _first_tainted(self, task_id: str, score: float, basis: str, offer: OfferFn) -> None:
        """The oldest input of a task that a detector flagged, else its oldest external input."""
        task = self.state.tasks.get(task_id)
        if task is None:
            return
        flagged = (r for r in task.inputs if task.flags.get(r) or self.state.flags.get(r))
        ref = next(flagged, None) or next((r for r in task.inputs if r.startswith(_EXTERNAL)), None)
        if ref is not None:
            offer(ref, score, basis, True)

    def _walk(self, task_id: str, offer: OfferFn) -> None:
        state = self.state
        queue: deque[tuple[str, int]] = deque([(task_id, 0)])
        visited: set[str] = set()
        while queue:
            current, depth = queue.popleft()
            task = state.tasks.get(current)
            if task is None or current in visited:
                continue
            visited.add(current)
            decay = _DECAY**depth
            config = task.config_version
            if config and config != state.first_config.get(task.agent_id, config):
                offer(f"config:{config}", 0.85 * decay, "configuration changed for the agent", True)
            for position, ref in enumerate(reversed(task.inputs)):
                recency = max(0.5, 1.0 - 0.05 * position)
                flags = task.flags.get(ref) or state.flags.get(ref)
                if flags:
                    detectors = ", ".join(sorted({s.detector for s in flags}))
                    offer(
                        ref,
                        _flag_score(flags) * decay * recency,
                        f"flagged input of task {current} ({detectors})",
                        _auto(flags),
                    )
                writer = state.writer.get(ref)
                if writer is not None and writer != current and depth < _MAX_DEPTH:
                    queue.append((writer, depth + 1))
                elif writer is None and (ref.startswith(_EXTERNAL) or ref.startswith("version:")):
                    offer(ref, 0.3 * decay * recency, f"external input read by task {current}")

    @staticmethod
    def select(candidates: list[RootCandidate]) -> RootCandidate | None:
        """The top candidate, when it may be used without an operator's confirmation."""
        return candidates[0] if candidates and candidates[0].auto else None
