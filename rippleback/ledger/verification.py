"""Pure chain verification shared by memory, Postgres and bundle readers."""

from __future__ import annotations

from collections.abc import Iterable
from typing import cast

from .hashing import GENESIS_HASH, verify_sealed_event
from .models import ChainError, ChainReport, EventMapping


def verify_events(
    events: Iterable[EventMapping], from_seq: int = 1, to_seq: int | None = None
) -> ChainReport:
    """Verify an inclusive range without trusting the storage implementation."""
    if from_seq < 1:
        raise ValueError("from_seq must be positive")
    materialized = list(events)
    numeric_sequences = [
        value for event in materialized if isinstance((value := event.get("seq")), int)
    ]
    upper = to_seq if to_seq is not None else max(numeric_sequences, default=from_seq - 1)
    if upper < from_seq:
        return ChainReport(True, from_seq, upper, 0, GENESIS_HASH, ())

    selected = [
        event
        for event in materialized
        if isinstance(event.get("seq"), int) and from_seq <= cast(int, event["seq"]) <= upper
    ]
    errors: list[ChainError] = []
    previous = GENESIS_HASH
    if from_seq > 1:
        prior = next(
            (event for event in materialized if event.get("seq") == from_seq - 1),
            None,
        )
        if prior is None or not isinstance(prior.get("hash"), str):
            errors.append(
                ChainError("E_PREV_MISSING", f"event {from_seq - 1} is needed to verify the range")
            )
        else:
            previous = cast(str, prior["hash"])

    expected = from_seq
    head_hash: str | None = None
    for event in selected:
        sequence = event.get("seq")
        if sequence != expected:
            errors.append(
                ChainError(
                    "E_SEQ_GAP",
                    f"expected sequence {expected}, found {sequence!r}",
                    sequence if isinstance(sequence, int) else None,
                )
            )
        event_errors = verify_sealed_event(event, expected, previous)
        for detail in event_errors:
            code = "E_PAYLOAD_HASH" if detail.startswith("payload_hash ") else "E_CHAIN_BROKEN"
            errors.append(ChainError(code, detail, sequence if isinstance(sequence, int) else None))
        stored_hash = event.get("hash")
        if isinstance(stored_hash, str):
            previous = stored_hash
            head_hash = stored_hash
        expected += 1

    if not selected:
        errors.append(ChainError("E_SEQ_GAP", f"no events found in {from_seq}..{upper}"))
    elif expected <= upper:
        errors.append(
            ChainError("E_SEQ_GAP", f"events end at {expected - 1}, expected through {upper}")
        )
    elif expected > upper + 1:
        # The loop's per-event checks report interior gaps. This branch is intentionally empty.
        pass

    return ChainReport(not errors, from_seq, upper, len(selected), head_hash, tuple(errors))
