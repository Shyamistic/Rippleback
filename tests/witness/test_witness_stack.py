"""The witness in its own container, against the real Postgres ledger, checked with rb-verify.

Needs the stack of deploy/compose.witness.yaml (see docs/WITNESS.md) and two variables:
RB_TEST_PG_DSN (the ledger owner on the host port) and RB_TEST_WITNESS_URL (the witness). The
witness remembers what it signed, so run this against a fresh stack: `down -v` after each run.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

import psycopg
import pytest

from rippleback.ledger import PostgresLedger
from rippleback.witness.core import GENESIS_HASH, event_hash

DSN = os.environ.get("RB_TEST_PG_DSN")
WITNESS = os.environ.get("RB_TEST_WITNESS_URL")
pytestmark = [
    pytest.mark.pg,
    pytest.mark.skipif(
        DSN is None or WITNESS is None, reason="RB_TEST_PG_DSN or RB_TEST_WITNESS_URL is not set"
    ),
]
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "verify"))
rb_verify = importlib.import_module("rb_verify.cli").main


def _builder() -> Any:
    spec = importlib.util.spec_from_file_location(
        "verify_bundle_builder", REPO / "verify" / "tests" / "bundle_builder.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _call(method: str, path: str) -> bytes:
    request = urllib.request.Request(f"{WITNESS}{path}", method=method)
    with urllib.request.urlopen(request, timeout=20) as response:
        return bytes(response.read())


def _ledger_events(connection: psycopg.Connection[Any]) -> list[dict[str, Any]]:
    return [dict(e) for e in PostgresLedger(connection=connection).events()]


def _bundle_with(
    built: Any, tmp: Path, name: str, events: list[dict[str, Any]], cps: bytes
) -> Path:
    def mutate(files: dict[str, bytes], receipt: dict[str, Any]) -> None:
        files["events.jsonl"] = b"".join(
            json.dumps(e, sort_keys=True).encode() + b"\n" for e in events
        )
        receipt["chain"]["head_hash"] = events[-1]["hash"]
        lines = [json.loads(x) for x in cps.decode().splitlines() if x.strip()]
        receipt["witness_checkpoints"] = lines
        files["witness/checkpoints.jsonl"] = cps

    return Path(_builder().mutate_bundle(built, tmp / name, mutate, resign=True))


def _run(bundle: Path, built: Any, *extra: str, report: Path) -> int:
    return int(
        rb_verify([str(bundle), "--pubkey", built.public_key, "--json", str(report), *extra])
    )


def _check1(report: Path) -> dict[str, Any]:
    return next(c for c in json.loads(report.read_text("utf-8"))["checks"] if c["id"] == 1)


def test_an_honest_bundle_passes_and_an_edit_after_the_checkpoint_fails(tmp_path: Path) -> None:
    fixture = REPO / "contracts" / "fixtures" / "events" / "incident_inc_0007.json"
    bodies = json.loads(fixture.read_text("utf-8"))
    with psycopg.connect(DSN, autocommit=True) as owner:  # type: ignore[arg-type]
        owner.execute("TRUNCATE public.events CASCADE")
        ledger = PostgresLedger(connection=owner)
        for body in bodies:
            ledger.append(
                {
                    k: v
                    for k, v in body.items()
                    if k not in {"seq", "prev_hash", "hash", "payload_hash"}
                }
            )
        written = _ledger_events(owner)
        assert [e["hash"] for e in written] == [e["hash"] for e in bodies], (
            "ledger reseals as fixture"
        )

        made = json.loads(_call("POST", "/observe"))
        assert made["checkpoint"]["seq"] == len(bodies) and made["status"] == "ok"
        pubkey = _call("GET", "/pubkey").decode().strip()
        served = _call("GET", "/checkpoints?gateway_id=rb-gw-dev-1")
        assert served.count(b"\n") == 1

        built = _builder().build_honest_bundle(tmp_path)
        url = f"{WITNESS}/checkpoints?gateway_id=rb-gw-dev-1"
        honest = _bundle_with(built, tmp_path, "honest.zip", written, served)
        report = tmp_path / "honest.json"
        assert _run(honest, built, "--witness", url, "--witness-pubkey", pubkey, report=report) == 0
        assert _check1(report)["result"] == "pass"

        # A forensic edit by the ledger owner: change event 5 and recompute every later hash.
        rows = _ledger_events(owner)
        rows[4]["payload"] = dict(rows[4]["payload"], tampered=True)
        for index in range(4, len(rows)):
            row = rows[index]
            row["prev_hash"] = rows[index - 1]["hash"] if index else GENESIS_HASH
            if index == 4:
                import hashlib

                import rfc8785

                row["payload_hash"] = hashlib.sha256(rfc8785.dumps(row["payload"])).hexdigest()
            row["hash"] = event_hash(row)
            owner.execute(
                "UPDATE public.events SET payload = %s::jsonb, payload_hash = %s, prev_hash = %s,"
                " hash = %s WHERE seq = %s",
                (
                    json.dumps(row["payload"]),
                    row["payload_hash"],
                    row["prev_hash"],
                    row["hash"],
                    row["seq"],
                ),
            )
        tampered = _ledger_events(owner)
        assert tampered[-1]["hash"] != written[-1]["hash"]

        bad = _bundle_with(built, tmp_path, "tampered.zip", tampered, served)
        bad_report = tmp_path / "tampered.json"
        code = _run(bad, built, "--witness", url, "--witness-pubkey", pubkey, report=bad_report)
        assert code == 1
        assert _check1(bad_report)["code"] == "E_WITNESS_MISMATCH"

        # Without the witness the same bundle's chain is internally consistent: only the
        # witness's earlier signature exposes the edit.
        bare = _bundle_with(built, tmp_path, "bare.zip", tampered, b"")
        bare_report = tmp_path / "bare.json"
        _run(bare, built, report=bare_report)
        assert _check1(bare_report)["result"] != "fail"

        # The witness itself refuses to countersign the rewritten history.
        after = json.loads(_call("POST", "/observe"))
        assert after["checkpoint"] is None and after["status"] == "alarm"
        assert "rewritten" in after["alarm"]
