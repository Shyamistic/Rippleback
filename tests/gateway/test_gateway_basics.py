"""Canonical hashing, time and identifier sources, and the tool error envelope."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime

import mcp_types as types
import pytest

from rippleback.gateway.canonical import CanonicalizationFailed, canonical_json, json_hash
from rippleback.gateway.errors import ErrorCode, error_code_of, error_result
from rippleback.gateway.sources import IdSource, epoch_seconds, rfc3339

IDENTIFIER = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def test_canonical_json_is_rfc8785() -> None:
    # D00-31: the float 1.0 encodes as 1, and keys sort by UTF-16 code units.
    expected = '{"a":[true,null,"é"],"b":1}'.encode()
    assert canonical_json({"b": 1.0, "a": [True, None, "é"]}) == expected


def test_json_hash_is_sha256_of_the_canonical_bytes() -> None:
    assert json_hash({"a": 1}) == hashlib.sha256(b'{"a":1}').hexdigest()


def test_values_outside_the_json_domain_are_rejected() -> None:
    with pytest.raises(CanonicalizationFailed):
        canonical_json({"amount": 2**60})


def test_rfc3339_and_epoch_seconds() -> None:
    moment = datetime(2026, 11, 27, 10, 15, 30, 123456, tzinfo=UTC)
    assert rfc3339(moment) == "2026-11-27T10:15:30.123Z"
    assert epoch_seconds(moment) == 1795774530


def test_id_source_is_deterministic_per_seed_and_matches_the_identifier_grammar() -> None:
    first, second, other = IdSource(7), IdSource(7), IdSource(8)
    minted = [first.next("call") for _ in range(3)]
    assert minted == [second.next("call") for _ in range(3)]
    assert other.next("call") not in minted
    assert len(set(minted)) == 3
    assert all(IDENTIFIER.match(value) for value in minted)
    assert first.next("task").startswith("task-")


def test_error_result_carries_the_code_in_structured_content_and_text() -> None:
    result = error_result(ErrorCode.FENCED, "version is fenced", version="version:v_1")
    assert result.is_error
    assert result.structured_content == {
        "error": "RB_FENCED",
        "message": "version is fenced",
        "retryable": True,
        "version": "version:v_1",
    }
    text = result.content[0]
    assert isinstance(text, types.TextContent)
    assert json.loads(text.text) == result.structured_content
    assert error_code_of(result) == "RB_FENCED"
    assert error_result(ErrorCode.DENIED, "no").structured_content["retryable"] is False


def test_error_code_of_ignores_results_that_are_not_errors() -> None:
    ok = types.CallToolResult(content=[], structured_content={"error": "RB_DENIED"})
    assert error_code_of(ok) is None
    odd = types.CallToolResult(content=[], structured_content={"error": "boom"}, is_error=True)
    assert error_code_of(odd) is None
