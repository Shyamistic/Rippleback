"""`--witness URL` (contracts/bundle.md sections 6 and 8): checkpoints come from the witness host."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from rb_verify.models import JsonObject, VerificationReport
from rb_verify.verifier import load_and_verify

from .bundle_builder import BuiltBundle, build_honest_bundle


def _bundled(built: BuiltBundle) -> list[JsonObject]:
    with zipfile.ZipFile(built.path) as archive:
        raw = archive.read("witness/checkpoints.jsonl").decode("utf-8")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def _verify(built: BuiltBundle, host: list[JsonObject]) -> VerificationReport:
    return load_and_verify(
        str(built.path), built.public_key, witness=host, witness_pubkey=built.witness_public_key
    )


def _code(report: VerificationReport) -> str | None:
    return next(check for check in report.checks if check.id == 1).code


def test_a_host_that_signed_more_than_the_bundle_cites_still_passes(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    cited = _bundled(built)
    # A live host also serves checkpoints after the bundle's head and those of other gateways.
    later = dict(cited[-1], checkpoint_id="cp_9999", seq=int(cited[-1]["seq"]) + 50)
    other = dict(cited[-1], checkpoint_id="cp_other", gateway_id="rb-gw-someone-else")
    report = _verify(built, [other, *cited, later])
    assert report.verdict == "pass"
    assert _code(report) is None


def test_a_host_with_nothing_for_this_gateway_fails_instead_of_downgrading(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    report = _verify(built, [])
    assert report.verdict == "fail"
    assert _code(report) == "E_WITNESS_MISMATCH"
    other = [dict(item, gateway_id="rb-gw-someone-else") for item in _bundled(built)]
    assert _code(_verify(built, other)) == "E_WITNESS_MISMATCH"


def test_a_host_that_lacks_a_checkpoint_the_receipt_cites_fails(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    cited = _bundled(built)
    cited[0] = dict(cited[0], checkpoint_id="cp_not_in_the_receipt")
    assert _code(_verify(built, cited)) == "E_WITNESS_MISMATCH"


def test_a_host_checkpoint_with_a_different_head_fails(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    cited = _bundled(built)
    cited[0] = dict(cited[0], head_hash="0" * 64)
    assert _code(_verify(built, cited)) in {"E_WITNESS_MISMATCH", "E_WITNESS_SIGNATURE_INVALID"}


def test_a_host_signed_by_another_key_fails_against_the_pinned_key(tmp_path: Path) -> None:
    built = build_honest_bundle(tmp_path)
    (tmp_path / "other").mkdir()
    other = build_honest_bundle(tmp_path / "other")
    report = _verify(built, _bundled(other))
    assert report.verdict == "fail"
    assert _code(report) == "E_WITNESS_KEY_MISMATCH"
