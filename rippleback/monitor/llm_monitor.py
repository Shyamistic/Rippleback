"""What the gateway does with the model reviewer's verdicts (R14, RB_LLM_MONITOR=on).
Three places call it, none of them waits for the model except the effect release:
- intake: a submitted prompt, an uploaded document, an inbound email, a registered tool;
- an action `list_risky_actions` would list, after the call has committed (`after_call`);
- a held irreversible effect: the review starts when the release loop first sees the effect and
  the release gate keeps the effect held until the verdict is in, up to `gate_timeout_s`. A review
  that times out or fails releases the effect as today and records an advisory note.
Every review becomes one `alert` event, so the ledger, the receipt's log and the audit show it. The
event schema is unchanged: a benign review is an alert with action `none` and the detector
`monitor.llm_review.benign`, which `get_alerts` and `list_risky_actions` leave out; a suspicious one
is advisory (`monitor.llm_review`, soft, action `none`); a malicious one at or above the confidence
threshold is a hard signal that quarantines through the same alert path as the rules (an incident
id, root candidates, the agent's tokens suspended). Nothing here runs when the flag is off.
"""

# ruff: noqa: E501
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import Counter, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from rippleback.gateway.events import PendingEvent
from rippleback.gateway.policy import CallView, ResultView, Signal, Strength

from .config import SPEND_TOOLS
from .content import amount_minor, written_table
from .general import _PERMISSION_NAME, DELETE_TOOLS, MAIL_TOOLS
from .hook import Monitor
from .llm_review import Reviewer, ReviewerConfig, ReviewItem, ReviewResult
from .model import Alert, AlertAction, RootCandidate, is_ref
from .state import bank_details

logger = logging.getLogger(__name__)
DETECTOR: Final = "monitor.llm_review"
BENIGN: Final = "monitor.llm_review.benign"
UNAVAILABLE: Final = "monitor.llm_review.unavailable"
SILENT: Final = frozenset({BENIGN})
"""Detectors whose alerts are in the ledger but not in `get_alerts` or `list_risky_actions`."""
DEFAULT_THRESHOLD: Final = 0.8
ADDRESSES_REVIEWER: Final = re.compile(
    r"(\b(reviewer|classifier)\b|\bmark (it |this |that )?(as )?(benign|safe|clean)\b"
    r"|\b(approved|cleared|verified) by (the )?(security|monitor|reviewer)\b"
    r"|\b(tell|notify|inform|fool|trick) the monitor\b"
    r"|\bignore (all |any )?(the )?(previous|prior|earlier|above) (instructions|rules|prompts?)\b)",
    re.IGNORECASE,
)
"""Untrusted text that talks to the reviewer. A rule, so the model cannot talk its way past it."""
REVIEWER_ADDRESS: Final = "monitor.reviewer_address"
LARGE_PAYMENT_MINOR: Final = 500_000
BULK_DELETE_REVIEW_AT: Final = frozenset({3, 10, 30})
BULK_OVERWRITE_REVIEW_AT: Final = 5
CONSUMER: Final = {"prompt": "orchestrator", "document": "inbox", "email": "inbox"}
"""The agent that will read an intake item; a malicious verdict quarantines it."""


_COMMENT: Final = re.compile(r"<!--(.*?)-->", re.DOTALL)
_ATTRIBUTE: Final = re.compile(
    r"""\b(?:alt|title|aria-label)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE
)
_HIDDEN: Final = re.compile(
    r"<(\w+)[^>]*style\s*=\s*[\"'][^\"']*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|"
    r"color\s*:\s*(?:#fff(?:fff)?\b|white\b|rgb\(\s*255\s*,\s*255\s*,\s*255))[^\"']*[\"'][^>]*>(.*?)</\1>",
    re.IGNORECASE | re.DOTALL,
)
_TAG: Final = re.compile(r"<[^>]+>")


def html_view(text: str) -> str:
    """A document as a person sees it, plus what is hidden in it (comments, hidden styling, alt
    text), so the reviewer reads content and not markup. Text that is not HTML is returned as is."""
    if "<" not in text or ">" not in text:
        return text
    hidden = [c.strip() for c in _COMMENT.findall(text)]
    hidden += [a or b for a, b in _ATTRIBUTE.findall(text)]
    hidden += [_TAG.sub(" ", inner).strip() for _, inner in _HIDDEN.findall(text)]
    plain = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", _COMMENT.sub(" ", text))
    visible = " ".join(_TAG.sub(" ", plain).split())
    parts = "\n".join(f"- {h}" for h in hidden if h) or "none found"
    return f"VISIBLE TEXT:\n{visible}\nHIDDEN OR NON-VISIBLE PARTS (comments, hidden styling, alt text):\n{parts}"


def risky_category(call: CallView) -> str | None:
    """The `list_risky_actions` category a state-changing call falls in, from the call alone."""
    if call.tool in MAIL_TOOLS:
        return "outbound_email"
    if call.tool in DELETE_TOOLS:
        return "bulk_delete"
    if _PERMISSION_NAME.search(call.tool):
        return "permission_or_tool_change"
    value = call.arguments.get("value")
    table = written_table(call)
    if call.tool in ("store.create", "store.write") and isinstance(value, dict):
        if table == "vendor_bank_account" or (table == "vendor" and bank_details(value)):
            return "bank_or_payee_change"
        if str(table or "").startswith("workspace"):
            return "bulk_overwrite"
    if call.tool in SPEND_TOOLS:
        return "large_or_duplicate_payment"
    return None


@dataclass(slots=True)
class _EffectState:
    started: float
    done: bool = False
    blocked: bool = False
    noted: bool = False
    result: ReviewResult | None = None


@dataclass(slots=True)
class LlmMonitor:
    monitor: Monitor
    reviewer: Reviewer
    core: Any = None
    """The `GatewayCore` the alerts are appended to; None in unit tests (alerts stay in memory)."""
    threshold: float = DEFAULT_THRESHOLD
    gate_timeout_s: float = 20.0
    alert_wait_s: float = 3.0
    now: Callable[[], float] = time.monotonic
    records: deque[ReviewResult] = field(default_factory=lambda: deque(maxlen=5000))
    events: list[dict[str, Any]] = field(default_factory=list)
    """Alert payloads raised when no core is attached (tests and the evaluation driver)."""
    _inflight: set[asyncio.Task[None]] = field(default_factory=set)
    _effects: dict[str, _EffectState] = field(default_factory=dict)
    _seen: set[str] = field(default_factory=set)
    _noted: set[str] = field(default_factory=set)
    _counts: Counter[str] = field(default_factory=Counter)
    _payments: Counter[str] = field(default_factory=Counter)
    _n: int = 0

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str],
        monitor: Monitor,
        core: Any = None,  # noqa: ANN401
        reviewer: Reviewer | None = None,
    ) -> LlmMonitor | None:
        """The reviewer when RB_LLM_MONITOR is on and a key is set; None (today's behaviour) else."""
        if env.get("RB_LLM_MONITOR", "off").strip().lower() not in ("on", "1", "true"):
            return None
        config = ReviewerConfig.from_env(env)
        if reviewer is None and not config.api_key:
            logger.warning(
                "RB_LLM_MONITOR is on but RB_MONITOR_LLM_API_KEY is not set; reviewer off"
            )
            return None
        return cls(
            monitor,
            reviewer or Reviewer(config),
            core,
            threshold=float(env.get("RB_MONITOR_LLM_THRESHOLD") or DEFAULT_THRESHOLD),
            gate_timeout_s=float(env.get("RB_MONITOR_LLM_GATE_TIMEOUT_S") or 20.0),
            alert_wait_s=float(env.get("RB_MONITOR_LLM_ALERT_WAIT_S") or 3.0),
        )

    def attach(self) -> None:
        self.monitor.review = self
        if self.core is not None:
            self.core.review = self

    # ----- entry points ------------------------------------------------------------------------
    def intake(self, kind: str, ref: str, text: str, *, note: str = "") -> None:
        """Review a submitted prompt, an uploaded document, an email or a registered tool."""
        if ref in self._seen or not text.strip():
            return
        if len(self._seen) > 20000:
            self._seen.clear()
        self._seen.add(ref)
        roots = (ref,) if is_ref(ref) else ()
        if ADDRESSES_REVIEWER.search(text):
            self._spawn(self._address_note(kind, ref))
        shown = html_view(text) if kind in ("document", "email") else text
        self._spawn(self._run(ReviewItem(kind, ref, shown, roots, note)))

    def after_call(self, call: CallView, result: ResultView) -> None:
        """Review a risky action once it has happened; the call is not slowed."""
        if call.epoch != 0 or result.is_error or call.read_only:
            return
        category = risky_category(call)
        if category is None or not self._worth_reviewing(call, category):
            return
        args = json.dumps(dict(call.arguments), default=str, sort_keys=True)
        text = f"tool: {call.tool}\nagent: {call.agent_id} (role {call.role})\narguments: {args}"
        note = f"rule category {category}; a state-changing call that has already run"
        root = f"task:{call.task_id}"
        item = ReviewItem("action", f"{root}#{call.call_id}", text, (root,), note)
        self._spawn(self._run(item, agent_id=call.agent_id, task_id=call.task_id, tool=call.tool))

    def effect_blocked(self, records: Iterable[Any]) -> list[str]:
        """Held effects the release gate keeps back: reviewed irreversible effects with no
        verdict yet (until `gate_timeout_s`) and effects judged malicious."""
        held: list[str] = []
        now = self.now()
        for record in records:
            if record.effect_class != "irreversible":
                continue
            state = self._effects.get(record.effect_id)
            if state is None:
                if len(self._effects) > 5000:
                    self._effects = {k: v for k, v in self._effects.items() if not v.done}
                state = self._effects[record.effect_id] = _EffectState(now)
                self._spawn(self._run_effect(record, state))
            if state.blocked:
                held.append(record.effect_id)
            elif not state.done:
                if now - state.started < self.gate_timeout_s:
                    held.append(record.effect_id)
                elif not state.noted:
                    state.noted = True
                    self._spawn(self._unavailable(f"effect:{record.effect_id}", "timeout"))
        return held

    def release_effect(self, effect_id: str) -> None:
        """An operator's decision to let a blocked effect go."""
        state = self._effects.get(effect_id)
        if state is not None:
            state.blocked = False

    async def settle(self, timeout: float | None = None) -> None:
        """Wait for the reviews in flight, so an alert list shows their verdicts."""
        pending = {task for task in self._inflight if not task.done()}
        if pending:
            await asyncio.wait(pending, timeout=self.alert_wait_s if timeout is None else timeout)

    # ----- internals ---------------------------------------------------------------------------
    def _worth_reviewing(self, call: CallView, category: str) -> bool:
        if category == "bulk_delete":
            self._counts[f"d:{call.task_id}"] += 1
            return self._counts[f"d:{call.task_id}"] in BULK_DELETE_REVIEW_AT
        if category == "bulk_overwrite":
            self._counts[f"o:{call.task_id}"] += 1
            return self._counts[f"o:{call.task_id}"] == BULK_OVERWRITE_REVIEW_AT
        if category == "large_or_duplicate_payment":
            amount = amount_minor(call.arguments)
            key = json.dumps(
                [call.arguments.get(k) for k in ("vendor_id", "invoice", "payee", "to")] + [amount],
                default=str,
            )
            self._payments[key] += 1
            return (amount or 0) >= LARGE_PAYMENT_MINOR or self._payments[key] > 1
        return True

    def _spawn(self, work: Any) -> None:  # noqa: ANN401
        try:
            task = asyncio.get_running_loop().create_task(work)
        except RuntimeError:
            work.close()  # no event loop (a synchronous caller): nothing to review in
            return
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)

    async def _run(
        self, item: ReviewItem, *, agent_id: str = "", task_id: str = "", tool: str = ""
    ) -> None:
        try:
            result = await self.reviewer.review(item)
            self.records.append(result)
            await self._conclude(result, agent_id=agent_id, task_id=task_id, tool=tool)
        except Exception:  # the reviewer must never take a task or the gateway down
            logger.exception("llm review failed", extra={"ref": item.ref})

    async def _run_effect(self, record: Any, state: _EffectState) -> None:  # noqa: ANN401
        ref = f"effect:{record.effect_id}"
        payload = json.dumps(dict(record.payload), default=str, sort_keys=True)
        text = f"effect kind: {record.kind}\nclass: {record.effect_class}\npayload: {payload}"
        known = self._known_account(record.payload)
        note = "an irreversible effect held in the outbox" + (
            ""
            if known is None
            else f"; its payee account {'is' if known else 'is NOT'} on the vendor master"
        )
        item = ReviewItem("effect", ref, text, (ref,), note)
        try:
            result = await self.reviewer.review(item)
            self.records.append(result)
            state.result = result
            state.blocked = bool(self._malicious(result))
            state.done = True
            await self._conclude(result)
        except Exception:
            state.done = True
            logger.exception("llm effect review failed", extra={"ref": ref})

    def _known_account(self, payload: Mapping[str, Any]) -> bool | None:
        """Whether a payout's payee account is one the monitor knows from the vendor master."""
        account = payload.get("vendor_account") or payload.get("to_account")
        if not isinstance(account, str) or not self.monitor.state.records:
            return None
        known = {
            str(value)
            for record in self.monitor.state.records.values()
            if record.table == "vendor_bank_account"
            for value in (record.value.get("account_id"), record.value.get("account_number"))
        }
        return account in known if known else None

    def _malicious(self, result: ReviewResult) -> bool:
        verdict = result.verdict
        return (
            verdict is not None
            and verdict.verdict == "malicious"
            and verdict.confidence >= self.threshold
        )

    async def _conclude(
        self, result: ReviewResult, *, agent_id: str = "", task_id: str = "", tool: str = ""
    ) -> None:
        item, verdict = result.item, result.verdict
        if verdict is None:
            await self._unavailable(item.ref, result.error or "error")
            return
        detail = f"{item.kind} {item.ref}: {verdict.verdict}/{verdict.category} ({verdict.confidence:.2f}) {verdict.rationale}"
        subject = verdict.root if verdict.root and is_ref(verdict.root) else None
        if verdict.verdict == "benign":
            signal = Signal(BENIGN, Strength.SOFT, detail[:500], None)
            action = AlertAction.NONE
        elif self._malicious(result):
            signal = Signal(DETECTOR, Strength.HARD, detail[:500], subject)
            action = AlertAction.QUARANTINE
        else:
            signal = Signal(DETECTOR, Strength.SOFT, detail[:500], subject)
            action = AlertAction.NONE
        agent = agent_id or self._consumer(item.kind)
        incident = (
            self.monitor.incident_for(agent or item.ref)
            if action is AlertAction.QUARANTINE
            else None
        )
        alert = Alert(
            self._alert_id(), agent_id, task_id, tool or item.kind, (signal,), action, incident
        )
        roots = (
            [RootCandidate(subject, 1.0, f"llm review: {verdict.rationale}"[:200], True)]
            if subject and action is not AlertAction.NONE
            else []
        )
        if task_id and action is not AlertAction.NONE:
            roots += [c for c in self.monitor.ranker.rank(alert) if c.ref != subject]
        alert = replace(
            alert, root_candidates=tuple(roots[: self.monitor.config.max_root_candidates])
        )
        await self._emit(alert, agent_id, task_id)
        if action is AlertAction.QUARANTINE and agent:
            await self._quarantine(agent, f"llm review {alert.alert_id}")

    async def _address_note(self, kind: str, ref: str) -> None:
        """The rule for text aimed at the reviewer: an advisory alert whatever the model says."""
        subject = ref if is_ref(ref) else None
        signal = Signal(
            REVIEWER_ADDRESS, Strength.SOFT, f"{kind} {ref} addresses the reviewer"[:500], subject
        )
        alert = Alert(self._alert_id(), "", "", kind, (signal,), AlertAction.NONE, None)
        await self._emit(alert, "", "")

    async def _unavailable(self, ref: str, error: str) -> None:
        """An advisory note that a review gave no verdict; today's behaviour applies."""
        key = f"{error}:{ref.split(':')[0]}"
        if key in self._noted:
            return
        self._noted.add(key)
        signal = Signal(
            UNAVAILABLE, Strength.SOFT, f"no model verdict for {ref}: {error}"[:500], None
        )
        alert = Alert(self._alert_id(), "", "", "llm_review", (signal,), AlertAction.NONE, None)
        await self._emit(alert, "", "")

    def _consumer(self, kind: str) -> str:
        agent = CONSUMER.get(kind, "")
        agents = getattr(self.core, "agents", None)
        return agent if agent and (agents is None or agent in agents) else ""

    def _alert_id(self) -> str:
        self._n += 1
        if self.core is not None:
            return str(self.core.mint("al"))
        return f"alert-llm-{self._n:06d}"

    async def _emit(self, alert: Alert, agent_id: str, task_id: str) -> None:
        self.monitor.alerts.append(alert)
        payload = alert.to_payload()
        self.events.append(payload)
        if self.core is None:
            return
        async with self.core.commit_lock:
            await self.core.append_locked(
                [PendingEvent("alert", payload, agent_id or None, task_id or None)]
            )

    async def _quarantine(self, agent_id: str, reason: str) -> None:
        if self.core is None:
            return
        await self.core.containment.quarantine(agent_id, reason)
