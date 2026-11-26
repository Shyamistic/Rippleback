"""Recompute the chain fields of the event fixture with RFC 8785 (JCS) canonical JSON.

Rules (contracts/DECISIONS.md D00-01 to D00-03):

    payload_hash = hex(SHA256(utf8(JCS(payload))))
    hash         = hex(SHA256(ascii(prev_hash) || utf8(JCS(event without "hash"))))

The genesis prev_hash is 64 zeros. The receipt fixture's chain head and witness checkpoint are
updated to the new head. Only hash strings are replaced, so the files keep their formatting.

Requires the reference implementation of RFC 8785: ``pip install rfc8785``.

Usage:
    python contracts/fixtures/regen_event_hashes.py          # rewrite the fixtures
    python contracts/fixtures/regen_event_hashes.py --check  # exit 1 if any value is stale
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import rfc8785

HERE = Path(__file__).resolve().parent
EVENTS = HERE / "events" / "incident_inc_0007.json"
RECEIPT = HERE / "receipt" / "receipt_inc_0007.json"
GENESIS = "0" * 64


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def recompute(events: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Return the correct payload_hash, prev_hash and hash for every event, in order."""
    out: list[dict[str, str]] = []
    prev = GENESIS
    for event in events:
        body = dict(event)
        body.pop("hash", None)
        body["payload_hash"] = sha256_hex(rfc8785.dumps(event["payload"]))
        body["prev_hash"] = prev
        digest = sha256_hex(prev.encode("ascii") + rfc8785.dumps(body))
        out.append(
            {"payload_hash": body["payload_hash"], "prev_hash": prev, "hash": digest},
        )
        prev = digest
    return out


def main(argv: list[str]) -> int:
    check_only = "--check" in argv
    events_text = EVENTS.read_text(encoding="utf-8")
    receipt_text = RECEIPT.read_text(encoding="utf-8")
    events: list[dict[str, Any]] = json.loads(events_text)

    replacements: dict[str, str] = {}
    stale = 0
    for event, want in zip(events, recompute(events), strict=True):
        seq = event.get("seq")
        for field in ("payload_hash", "prev_hash", "hash"):
            have = str(event[field])
            if have != want[field]:
                stale += 1
                print(f"seq {seq}: {field} {have[:12]}... -> {want[field][:12]}...")
                if field != "prev_hash":
                    replacements[have] = want[field]

    if stale == 0:
        print(f"{EVENTS.name}: all {len(events)} events match RFC 8785.")
        return 0
    if check_only:
        print(f"{stale} stale value(s). Run without --check to regenerate.")
        return 1

    for old, new in replacements.items():
        events_text = events_text.replace(old, new)
        receipt_text = receipt_text.replace(old, new)
    EVENTS.write_text(events_text, encoding="utf-8")
    RECEIPT.write_text(receipt_text, encoding="utf-8")

    check = recompute(json.loads(events_text))
    head = check[-1]["hash"]
    print(f"Rewrote {EVENTS.name} and {RECEIPT.name}. New head hash: {head}")
    if head not in receipt_text:
        print("Warning: the new head hash does not appear in the receipt fixture.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
