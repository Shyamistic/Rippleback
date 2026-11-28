"""Cursor pagination shared by every list tool (contract section 3, decision OPS-07).

List tools return the newest entries first. A cursor is an opaque, seq-based string: it carries
the exclusive upper bound for the next page and a digest of the filters it was issued with, so a
cursor reused with other filters, or after the demo was reset, is refused in plain words instead
of silently returning a different list. Pages are also bounded in size, so one result never
exceeds about 60,000 characters whatever the items hold.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from .args import Args
from .envelope import JsonObject, invalid_input

DEFAULT_LIMIT: Final = 20
MAX_LIMIT: Final = 100
MAX_RESULT_CHARS: Final = 60_000
_ENVELOPE_RESERVE: Final = 400
_VERSION: Final = "c1"


@dataclass(frozen=True)
class Window:
    """Which page to read: entries with `seq < before_seq` (all when None), at most `limit`."""

    before_seq: int | None
    limit: int


@dataclass(frozen=True)
class SeqPage:
    """A backend's answer to a list query: `(seq, item)` pairs, newest first, and `has_more`."""

    items: list[tuple[int, JsonObject]]
    has_more: bool


def filters_digest(filters: Mapping[str, object]) -> str:
    encoded = json.dumps(dict(filters), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:12]


def encode_cursor(before_seq: int, filters: Mapping[str, object]) -> str:
    raw = f"{_VERSION}|{before_seq}|{filters_digest(filters)}".encode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str, filters: Mapping[str, object]) -> int:
    """Return the cursor's `before_seq`, or raise `invalid_input` in plain words."""
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
    except (binascii.Error, UnicodeError, ValueError):
        raise invalid_input(
            "That cursor is not one this server issued; start again without a cursor."
        ) from None
    parts = raw.split("|")
    if len(parts) != 3 or parts[0] != _VERSION or not parts[1].isdigit():
        raise invalid_input(
            "That cursor is not one this server issued; start again without a cursor."
        )
    if parts[2] != filters_digest(filters):
        raise invalid_input(
            "That cursor belongs to a different query, or the demo was reset since it was issued; "
            "start again without a cursor."
        )
    return int(parts[1])


def read_window(args: Args, filters: Mapping[str, object]) -> Window:
    """Parse `cursor` and `limit` (default 20; above 100 is read as 100)."""
    limit = args.integer("limit", default=DEFAULT_LIMIT, minimum=1)
    assert limit is not None
    cursor = args.string("cursor", max_length=200)
    before = decode_cursor(cursor, filters) if cursor is not None else None
    return Window(before_seq=before, limit=min(limit, MAX_LIMIT))


def page_result(
    page: SeqPage,
    filters: Mapping[str, object],
    *,
    max_chars: int = MAX_RESULT_CHARS,
) -> JsonObject:
    """`{items, next_cursor, returned}`, trimmed so the serialised result fits in `max_chars`."""
    budget = max_chars - _ENVELOPE_RESERVE
    kept: list[JsonObject] = []
    last_seq: int | None = None
    used = 0
    for seq, item in page.items:
        size = len(json.dumps(item, ensure_ascii=False, separators=(",", ":"))) + 1
        if kept and used + size > budget:
            break
        kept.append(item)
        used += size
        last_seq = seq
    trimmed = len(kept) < len(page.items)
    more = trimmed or page.has_more
    next_cursor = encode_cursor(last_seq, filters) if more and last_seq is not None else None
    return {"items": kept, "next_cursor": next_cursor, "returned": len(kept)}


def slice_newest_first(
    entries: Sequence[tuple[int, JsonObject]],
    window: Window,
) -> SeqPage:
    """Page an ascending `(seq, item)` sequence newest first. Used by in-memory backends."""
    selected: list[tuple[int, JsonObject]] = []
    has_more = False
    for seq, item in reversed(entries):
        if window.before_seq is not None and seq >= window.before_seq:
            continue
        if len(selected) == window.limit:
            has_more = True
            break
        selected.append((seq, item))
    return SeqPage(items=selected, has_more=has_more)
