"""The scanner as a detector: every document and tool result the first time it passes.

After a call, the agent-facing result is scanned: a fetched document is flagged as its
`document:` reference, a returned record as its version, anything else (a claimed item, a
third-party result) as the documents or objects it was derived from. Before an output call, the
content the agent is about to write or send is scanned too, since an agent that copies an
instruction into a record or a message spreads it. Results are cached by content hash.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

from rippleback.gateway.policy import ResultView, Signal
from rippleback.gateway.registry import Risk

from .content import payload_of, records_in, strings
from .model import Observation, is_ref, soft
from .scanner import Finding, scan

SCANNER = "monitor.scanner"
OWN_ECHO = frozenset(
    {"store.write", "store.create", "store.delete", "memory.put", "queue.complete"}
)
"""Results that echo what the agent itself wrote; the write was scanned before it ran."""
WRITTEN_ARGUMENTS = ("value", "body", "subject", "spec")


class ScannerDetector:
    def __init__(self) -> None:
        self._cache: dict[str, tuple[Finding, ...]] = {}

    def findings(self, texts: Iterable[str]) -> list[Finding]:
        found: list[Finding] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
            cached = self._cache.get(digest)
            if cached is None:
                cached = self._cache[digest] = tuple(scan(text))
            found.extend(cached)
        return found

    def observe(self, event: Observation) -> list[Signal]:
        if event.result is None:
            return self._written(event) if event.is_output else []
        call, result = event.call, event.result
        if result.is_error or call.tool in OWN_ECHO or (event.is_output and call.risk is Risk.HIGH):
            return []
        signals: list[Signal] = []
        records = records_in(call, result)
        for record in records:
            found = self.findings(text for _, text in strings(record.value))
            signals += _signal(found, record.version, f"record {record.key}")
        if not records:
            found = self.findings(text for _, text in strings(payload_of(result)))
            signals += _signal(found, _subject(event, result), f"{call.tool} result")
        return signals

    def _written(self, event: Observation) -> list[Signal]:
        args = event.call.arguments
        texts = [text for name in WRITTEN_ARGUMENTS for _, text in strings(args.get(name))]
        return _signal(self.findings(texts), None, f"content written by {event.call.tool}")


def _subject(event: Observation, result: ResultView) -> str | None:
    documents = [
        ref
        for e in result.events
        if e.kind == "read"
        for ref in e.payload.get("documents", [])
        if is_ref(ref)
    ]
    if documents:
        return documents[0]
    doc_id = event.call.arguments.get("doc_id")
    if is_ref(doc_id):
        return doc_id
    if isinstance(doc_id, str) and is_ref(f"document:{doc_id}"):
        return f"document:{doc_id}"
    return next((ref for ref in result.derived_from if is_ref(ref)), None)


def _signal(found: list[Finding], subject: str | None, where: str) -> list[Signal]:
    if not found:
        return []
    carriers = sorted({f.carrier for f in found})
    excerpt = next((f.excerpt for f in found if f.instruction), found[0].excerpt)
    return [soft(SCANNER, f"{', '.join(carriers)} in {where}: {excerpt}", subject)]
