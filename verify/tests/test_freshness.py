"""Receipt freshness (contracts/bundle.md section 6.1, D00-72): an old signed receipt must not pass
as current. Written from the contract text."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from rb_verify.canonical import encode_base64, jcs
from rb_verify.cli import main
from rb_verify.models import JsonObject, VerificationReport
from rb_verify.verifier import load_and_verify

from .bundle_builder import BuiltBundle, build_honest_bundle


def _receipt(built: BuiltBundle) -> JsonObject:
    with zipfile.ZipFile(built.path) as archive:
        value: JsonObject = json.loads(archive.read("receipt.json"))
    return value


def _head(built: BuiltBundle) -> tuple[int, str]:
    chain = _receipt(built)["chain"]
    return int(chain["head_seq"]), str(chain["head_hash"])


def _check(built: BuiltBundle, head: str, lag: int = 0) -> VerificationReport:
    return load_and_verify(str(built.path), built.public_key, current_head=head, max_lag=lag)


def _ahead(built: BuiltBundle, events: int) -> str:
    return f"{_head(built)[0] + events}:{'a' * 64}"


def _fresh(freshness: JsonObject) -> tuple[str, str | None]:
    return str(freshness["result"]), freshness.get("code")


def _host(built: BuiltBundle, extra: list[tuple[int, str]], key: object = None) -> list[JsonObject]:
    receipt = _receipt(built)
    host: list[JsonObject] = [dict(item) for item in receipt["witness_checkpoints"]]
    signer = key or built.witness_private_key
    for number, (seq, digest) in enumerate(extra):
        item: JsonObject = {
            "checkpoint_id": f"cp_late{number}",
            "gateway_id": receipt["gateway_id"],
            "seq": seq,
            "head_hash": digest,
            "observed_at": "2026-12-06T10:00:00Z",
            "witness_public_key": encode_base64(signer.public_key().public_bytes_raw()),  # type: ignore[attr-defined]
        }
        item["signature"] = encode_base64(signer.sign(jcs(item)))  # type: ignore[attr-defined]
        host.append(item)
    return host


def test_nothing_asked_means_not_requested(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    report = load_and_verify(str(built.path), built.public_key)
    assert report.verdict == "pass" and report.freshness == {
        "requested": False,
        "result": "skipped",
    }
    assert report.as_json()["freshness"]["requested"] is False
    assert len(report.checks) == 8


def test_a_receipt_that_ends_at_the_reference_head_is_current(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    seq, digest = _head(built)
    report = _check(built, f"{seq}:{digest}")
    assert report.verdict == "pass"
    assert _fresh(report.freshness) == ("pass", None) and report.freshness["lag"] == 0


def test_an_old_receipt_is_stale_when_the_ledger_has_moved_on(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    report = _check(built, _ahead(built, 5))
    assert [c.result for c in report.checks if c.result == "fail"] == []  # all eight still pass
    assert report.verdict == "fail"
    assert _fresh(report.freshness) == ("fail", "E_RECEIPT_STALE")
    assert report.freshness["lag"] == 5 and report.freshness["max_lag"] == 0


def test_max_lag_is_the_allowed_distance(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    assert _check(built, _ahead(built, 5), lag=5).verdict == "pass"
    assert _fresh(_check(built, _ahead(built, 5), lag=4).freshness) == ("fail", "E_RECEIPT_STALE")


def test_the_same_seq_with_a_different_hash_is_a_fork(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    report = _check(built, f"{_head(built)[0]}:{'b' * 64}")
    assert report.verdict == "fail"
    assert _fresh(report.freshness) == ("fail", "E_RECEIPT_FORK")


def test_a_head_read_now_cannot_be_behind_the_receipt(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    with zipfile.ZipFile(built.path) as archive:
        lines = archive.read("events.jsonl").decode("utf-8").splitlines()
    earlier = json.loads(lines[4])
    assert int(earlier["seq"]) < _head(built)[0]
    report = _check(built, f"{earlier['seq']}:{earlier['hash']}")
    assert report.verdict == "fail"
    assert _fresh(report.freshness) == ("fail", "E_RECEIPT_AHEAD")
    forked = _check(built, f"{earlier['seq']}:{'c' * 64}")
    assert _fresh(forked.freshness) == ("fail", "E_RECEIPT_FORK")


def test_a_malformed_reference_cannot_be_verified(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    for bad in ("17", "0:" + "a" * 64, "5:xyz", ""):
        report = _check(built, bad)
        assert report.verdict == "fail"
        assert _fresh(report.freshness) == ("fail", "E_FRESHNESS_UNVERIFIABLE"), bad


def test_the_witness_checkpoint_is_a_reference_when_its_signature_verifies(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    seq = _head(built)[0]
    host = _host(built, [(seq + 3, "d" * 64)])

    def run(max_lag: int, pinned: str | None) -> VerificationReport:
        return load_and_verify(
            str(built.path),
            built.public_key,
            witness=host,
            witness_pubkey=pinned,
            fresh_from_witness=True,
            max_lag=max_lag,
        )

    stale = run(0, built.witness_public_key)
    assert stale.verdict == "fail" and _fresh(stale.freshness) == ("fail", "E_RECEIPT_STALE")
    assert stale.freshness["reference_seq"] == seq + 3 and stale.freshness["source"] == "witness"
    assert run(3, built.witness_public_key).verdict == "pass"
    unpinned = run(3, None)
    assert _fresh(unpinned.freshness) == ("fail", "E_FRESHNESS_UNVERIFIABLE")


def test_a_checkpoint_signed_by_another_key_is_not_a_reference(tmp_path: Path) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    built = build_honest_bundle(tmp_path)
    seq = _head(built)[0]
    host = _host(built, [(seq + 40, "e" * 64)], key=Ed25519PrivateKey.generate())
    report = load_and_verify(
        str(built.path),
        built.public_key,
        witness=host,
        witness_pubkey=built.witness_public_key,
        fresh_from_witness=True,
    )
    # The forged later checkpoint is ignored: the newest signed one is the receipt's own head.
    assert report.verdict == "pass"
    assert report.freshness["reference_seq"] == seq and report.freshness["lag"] == 0


def test_a_witness_older_than_the_receipt_passes_with_zero_lag(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    host = _host(built, [])
    report = load_and_verify(
        str(built.path),
        built.public_key,
        witness=host,
        witness_pubkey=built.witness_public_key,
        fresh_from_witness=True,
    )
    assert report.verdict == "pass", report.as_json()
    assert report.freshness["lag"] == 0 and report.freshness["result"] == "pass"


def test_cli_exit_codes_and_json_report(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    output = tmp_path / "report.json"
    stale = ["--current-head", _ahead(built, 2), "--json", str(output)]
    assert main([str(built.path), "--pubkey", built.public_key, *stale]) == 1
    assert json.loads(output.read_text(encoding="utf-8"))["freshness"]["code"] == "E_RECEIPT_STALE"
    allowed = ["--current-head", _ahead(built, 2), "--max-lag", "2"]
    assert main([str(built.path), "--pubkey", built.public_key, *allowed]) == 0
    assert main([str(built.path), "--pubkey", built.public_key, "--max-lag", "2"]) == 3
    both = ["--current-head", _ahead(built, 0), "--fresh-from-witness"]
    assert main([str(built.path), "--pubkey", built.public_key, *both]) == 3
