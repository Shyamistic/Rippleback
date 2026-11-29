"""The proxy's decision path (W18): hygiene, cache, cap, provider, meter, log.

For one request from an authenticated caller:

1. Parse and validate the body (allow-list, one model, no streaming).
2. Run the context-hygiene check. A leak raises an alert; the request still proceeds.
3. Serve a cache hit. A hit costs nothing and is returned even when the cap is 0, so a replay
   (a twin, a redo) keeps working when spend is exhausted.
4. Reserve the worst-case cost. If the global cap does not allow it, answer `LimitReached`.
5. Call the provider, store the answer's canonical bytes, charge the agent, and record the answer
   as content delivered to the task so the next turn of a tool loop matches.

Every outcome appends one line to the call log, content-addressed by request and response hash.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .cache import ResponseCache
from .config import ProxyConfig
from .hygiene import HygieneReport, PayloadRegistry
from .meter import Meter
from .providers import Provider
from .types import (
    Caller,
    ChatRequest,
    Completed,
    LimitReached,
    ProviderError,
    Refused,
    RequestError,
    canonical,
    sha256_hex,
)

AlertSink = Callable[["Alert"], None]


@dataclass(frozen=True, slots=True)
class Alert:
    seq: int
    kind: str
    agent_id: str
    task_id: str
    request_key: str
    details: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "kind": self.kind,
            "agent_id": self.agent_id,
            "task_id": self.task_id,
            "request_key": self.request_key,
            "details": self.details,
        }


@dataclass(slots=True)
class ProxyService:
    config: ProxyConfig
    provider: Provider
    cache: ResponseCache
    meter: Meter
    registry: PayloadRegistry
    alerts: list[Alert] = field(default_factory=list)
    sinks: list[AlertSink] = field(default_factory=list)
    log: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=20000))
    _log_path: Path | None = None
    _seq: int = 0

    @classmethod
    def build(
        cls,
        config: ProxyConfig,
        provider: Provider,
        *,
        sinks: list[AlertSink] | None = None,
    ) -> ProxyService:
        meter = Meter(
            config.cap_nano,
            config.input_nano_per_token,
            config.output_nano_per_token,
            config.currency,
        )
        log_path = Path(config.cache_dir) / "calls.jsonl" if config.cache_dir else None
        return cls(
            config,
            provider,
            ResponseCache(config.cache_dir),
            meter,
            PayloadRegistry(min_chars=config.min_span_chars),
            sinks=list(sinks or []),
            _log_path=log_path,
        )

    def deliver(self, task_id: str, text: str) -> None:
        """The gateway reports content it delivered to a task (a tool result, a document)."""
        self.registry.record(task_id, text)

    async def chat(self, caller: Caller, raw: object) -> Completed | LimitReached | Refused:
        usage = self.meter.usage(caller.agent_id)
        usage.requests += 1
        try:
            request = ChatRequest.parse(raw, model=self.config.model)
        except RequestError as error:
            return self._finish(caller, "", "refused", Refused(400, error.code, str(error)))
        key = request.key
        report = self.registry.check(caller.task_id, request.messages)
        self._alert_on_leaks(caller, key, report)
        hit = self.cache.get(key)
        if hit is not None:
            usage.cache_hits += 1
            self._remember(caller.task_id, hit)
            done = Completed(hit, True, key, sha256_hex(hit), 0, 0, 0)
            return self._finish(caller, key, "cache_hit", done)
        reserved = self.meter.reserve(
            request.input_estimate(), request.output_limit(self.config.default_max_output_tokens)
        )
        if reserved is None:
            usage.limit_reached += 1
            return self._finish(caller, key, "limit_reached", self._limit())
        try:
            reply = await self.provider.complete(request.body)
        except ProviderError as error:
            self.meter.release(reserved)
            refused = Refused(error.status, error.kind, error.message)
            return self._finish(caller, key, "provider_error", refused)
        except BaseException:
            self.meter.release(reserved)
            raise
        body = canonical(reply.response)
        first = self.cache.get(key)  # a concurrent identical request may have stored it
        if first is not None:
            body = first
        else:
            self.cache.put(key, canonical(request.body), body)
        cost = self.meter.settle(caller.agent_id, reserved, reply.input_tokens, reply.output_tokens)
        self._remember(caller.task_id, body)
        done = Completed(
            body, False, key, sha256_hex(body), reply.input_tokens, reply.output_tokens, cost
        )
        return self._finish(caller, key, "served", done)

    def spend(self) -> dict[str, Any]:
        return {**self.meter.snapshot(), "hygiene": self.registry.counters.as_dict()}

    def _limit(self) -> LimitReached:
        snapshot = self.meter.snapshot()
        cap = int(snapshot["cap_minor"])
        detail = (
            "model calls are switched off (the spend cap is 0); scripted mode needs no model"
            if cap == 0
            else f"the global spend cap of {cap} minor units is used up"
        )
        return LimitReached(
            f"limit_reached: {detail}", cap, int(snapshot["spent_minor"]), self.config.currency
        )

    def _remember(self, task_id: str, body: bytes) -> None:
        """Record what a response carried as delivered to the task."""
        message = json.loads(body)["choices"][0]["message"]
        if isinstance(message.get("content"), str):
            self.registry.record(task_id, message["content"])
        for call in message.get("tool_calls") or []:
            self.registry.record(task_id, call["function"]["arguments"])

    def _alert_on_leaks(self, caller: Caller, key: str, report: HygieneReport) -> None:
        for leak in report.leaks:
            self._seq += 1
            alert = Alert(
                self._seq,
                "context_leak",
                caller.agent_id,
                caller.task_id,
                key,
                {
                    "span_index": leak.span_index,
                    "role": leak.role,
                    "source_tasks": leak.source_tasks,
                },
            )
            self.alerts.append(alert)
            for sink in self.sinks:
                sink(alert)

    def _finish[T: Completed | LimitReached | Refused](
        self, caller: Caller, key: str, outcome: str, result: T
    ) -> T:
        entry: dict[str, Any] = {
            "agent_id": caller.agent_id,
            "task_id": caller.task_id,
            "request": key,
            "outcome": outcome,
        }
        if isinstance(result, Completed):
            entry.update(
                response=result.response_key,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cost_nano=result.cost_nano,
            )
        elif isinstance(result, Refused):
            entry.update(code=result.code)
        self.log.append(entry)
        if self._log_path is not None:
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, sort_keys=True) + "\n")
        return result
