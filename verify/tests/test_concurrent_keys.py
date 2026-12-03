"""Concurrent keys (contracts/bundle.md section 4, D00-62), written from the contract text.

The verifier derives the clean keys written after the install fence's cutoff and requires the
receipt's list to match it and the clean files to hold every other clean key.
"""

from __future__ import annotations

from typing import Any

from rb_verify.bundle import BundleError
from rb_verify.verifier import _concurrent_keys_error

CUTOFF = 10


class FakeBundle:
    def __init__(self, versions: list[dict[str, Any]]) -> None:
        self.files = {
            "state/versions.jsonl": versions,
            "events.jsonl": [
                {"kind": "fence", "payload": {"operation": "install", "cutoff_seq": CUTOFF}}
            ],
        }

    def json_lines(self, name: str) -> list[dict[str, Any]]:
        if name not in self.files:
            raise BundleError("E_BUNDLE", f"no {name}")
        return self.files[name]  # type: ignore[return-value]


def version(key: str, seq: int | None, epoch: int = 0) -> dict[str, Any]:
    return {
        "version_id": f"version:{key}@{seq}",
        "record_key": key,
        "writer_event_seq": seq,
        "epoch": epoch,
    }


VERSIONS = [
    version("a:clean", None),  # seeded, never touched
    version("b:damaged", 4),
    version("b:damaged", 20, epoch=1),  # restored by the repair
    version("c:lane", None),
    version("c:lane", 15),  # a clean lane wrote it after the fence
    version("d:new", 16),  # a clean lane created it after the fence
]


def check(listed: object, clean_keys: set[str]) -> str | None:
    clean = {} if listed is None else {"concurrent_keys": listed}
    return _concurrent_keys_error(
        FakeBundle(VERSIONS),  # type: ignore[arg-type]
        clean,
        clean_keys,
        {"b:damaged"},
        {"b:damaged"},
    )


def test_a_receipt_that_lists_the_derived_keys_and_keeps_the_rest_passes() -> None:
    assert check(["c:lane", "d:new"], {"a:clean"}) is None


def test_a_receipt_without_the_field_is_not_checked() -> None:
    assert check(None, set()) is None


def test_hiding_a_key_a_clean_lane_wrote_is_not_the_same_as_listing_it() -> None:
    assert check(["d:new"], {"a:clean"}) is not None  # c:lane was written after the fence


def test_listing_a_key_nobody_wrote_after_the_fence_fails() -> None:
    assert check(["a:clean", "c:lane", "d:new"], set()) is not None


def test_a_clean_key_left_out_of_the_clean_files_fails() -> None:
    assert check(["c:lane", "d:new"], set()) is not None


def test_a_concurrent_key_left_in_the_clean_files_fails() -> None:
    assert check(["c:lane", "d:new"], {"a:clean", "c:lane"}) is not None


def test_a_repair_touched_key_cannot_be_called_concurrent() -> None:
    assert check(["b:damaged", "c:lane", "d:new"], {"a:clean"}) is not None
