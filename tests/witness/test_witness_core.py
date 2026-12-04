"""The witness in process, on a memory source. The real stack test is test_witness_stack.py."""

from __future__ import annotations

import ast
import base64
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import rfc8785
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from rippleback.witness.core import GENESIS_HASH, Witness, event_hash

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "contracts" / "fixtures" / "events" / "incident_inc_0007.json"


class MemorySource:
    def __init__(self, events: list[dict[str, Any]]) -> None:
        self.rows = events

    def head(self) -> tuple[int, str] | None:
        return (self.rows[-1]["seq"], self.rows[-1]["hash"]) if self.rows else None

    def hash_at(self, seq: int) -> str | None:
        return next((e["hash"] for e in self.rows if e["seq"] == seq), None)

    def events(self, after_seq: int, limit: int) -> list[dict[str, Any]]:
        return [e for e in self.rows if e["seq"] > after_seq][:limit]


def fixture() -> list[dict[str, Any]]:
    return json.loads(FIXTURE.read_text("utf-8"))  # type: ignore[no-any-return]


def append(rows: list[dict[str, Any]], count: int) -> None:
    for _ in range(count):
        event = copy.deepcopy(rows[-1])
        event.update(seq=rows[-1]["seq"] + 1, prev_hash=rows[-1]["hash"], payload=dict(note="x"))
        event["payload_hash"] = hashlib.sha256(rfc8785.dumps(event["payload"])).hexdigest()
        event["kind"] = "alert"
        event["hash"] = event_hash(event)
        rows.append(event)


def rechain(rows: list[dict[str, Any]], start: int) -> None:
    """What an attacker with write access does: edit, then recompute every later hash."""
    for index in range(start, len(rows)):
        event = rows[index]
        event["prev_hash"] = rows[index - 1]["hash"] if index else GENESIS_HASH
        event["hash"] = event_hash(event)


def make(tmp_path: Path, rows: list[dict[str, Any]]) -> tuple[Witness, MemorySource]:
    source = MemorySource(rows)
    return Witness(
        source, Ed25519PrivateKey.generate(), "rb-gw-dev-1", tmp_path / "cp.jsonl"
    ), source


def test_the_fixture_chain_is_what_the_witness_recomputes() -> None:
    rows = fixture()
    assert all(event_hash(e) == e["hash"] for e in rows)


def test_it_signs_the_head_and_the_signature_verifies_over_the_jcs_body(tmp_path: Path) -> None:
    witness, _ = make(tmp_path, fixture())
    made = witness.observe()
    assert made is not None
    assert (made["seq"], made["head_hash"]) == (17, fixture()[-1]["hash"])
    assert made["gateway_id"] == "rb-gw-dev-1" and made["checkpoint_id"] == "cp_0001"
    body = {k: v for k, v in made.items() if k != "signature"}
    key = Ed25519PublicKey.from_public_bytes(base64.b64decode(made["witness_public_key"]))
    key.verify(base64.b64decode(made["signature"]), rfc8785.dumps(body))
    with pytest.raises(InvalidSignature):
        key.verify(base64.b64decode(made["signature"]), rfc8785.dumps({**body, "seq": 16}))
    assert witness.observe() is None  # nothing new


def test_it_extends_its_chain_and_reloads_from_disk(tmp_path: Path) -> None:
    rows = fixture()
    witness, _ = make(tmp_path, rows)
    witness.observe()
    append(rows, 3)
    second = witness.observe()
    assert second is not None and second["seq"] == 20 and second["checkpoint_id"] == "cp_0002"
    again = Witness(
        MemorySource(rows), Ed25519PrivateKey.generate(), "rb-gw-dev-1", tmp_path / "cp.jsonl"
    )
    assert again.status.last_seq == 20 and len(again.checkpoints()) == 2


def test_an_edit_that_leaves_the_stored_hashes_is_refused(tmp_path: Path) -> None:
    rows = fixture()
    witness, _ = make(tmp_path, rows)
    witness.observe()
    append(rows, 2)
    rows[-1]["payload"] = {"note": "edited"}
    assert witness.observe() is None
    assert witness.status.alarm is not None and "payload hash" in witness.status.alarm


def test_a_rewrite_of_a_witnessed_event_is_refused_even_when_it_is_rechained(
    tmp_path: Path,
) -> None:
    rows = fixture()
    witness, source = make(tmp_path, rows)
    first = witness.observe()
    assert first is not None
    rows[4]["payload"] = dict(rows[4]["payload"], tampered=True)
    rows[4]["payload_hash"] = hashlib.sha256(rfc8785.dumps(rows[4]["payload"])).hexdigest()
    rechain(rows, 4)
    append(rows, 2)
    assert source.head()[1] != first["head_hash"]  # type: ignore[index]
    assert witness.observe() is None
    assert witness.status.alarm is not None and "rewritten" in witness.status.alarm
    assert len(witness.checkpoints()) == 1  # and it stays refused
    assert witness.observe() is None


def test_a_head_that_goes_backwards_is_refused(tmp_path: Path) -> None:
    rows = fixture()
    witness, _ = make(tmp_path, rows)
    witness.observe()
    del rows[-3:]
    assert witness.observe() is None
    assert witness.status.alarm is not None and "went back" in witness.status.alarm


def test_a_broken_chain_on_first_sight_is_not_signed(tmp_path: Path) -> None:
    rows = fixture()
    rows[6]["prev_hash"] = "1" * 64
    witness, _ = make(tmp_path, rows)
    assert witness.observe() is None
    assert witness.status.alarm is not None and "chain broken at seq 7" in witness.status.alarm


def test_the_witness_imports_nothing_else_from_rippleback() -> None:
    offenders: list[str] = []
    for path in (REPO / "rippleback" / "witness").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            offenders += [
                f"{path.name} imports {n}" for n in names if n.split(".")[0] == "rippleback"
            ]
    assert offenders == []
