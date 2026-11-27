"""W11 rb-check bundle acceptance tests."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from harness.check import check_bundle, main

REPO = Path(__file__).resolve().parents[2]
RECEIPT = REPO / "contracts" / "fixtures" / "receipt" / "receipt_inc_0007.json"
EVENTS = REPO / "contracts" / "fixtures" / "events" / "incident_inc_0007.json"


def _write_bundle(path: Path, *, broken: str | None = None) -> None:
    receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    if broken == "missing-member":
        receipt["effects"] = []
    if broken == "roots":
        receipt["clean_set_merkle"]["root_after"] = "0" * 64
    if broken == "overclaim":
        receipt["restored_versions"].append(
            {
                "tainted_version": "version:never",
                "mode": "restore",
            }
        )
        receipt["counts"]["restored"] += 1
    events = json.loads(EVENTS.read_text(encoding="utf-8"))
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("receipt.json", json.dumps(receipt))
        archive.writestr("events.jsonl", "\n".join(json.dumps(event) for event in events) + "\n")
        leaves = [
            {
                "record_key": "invoice:INV7",
                "version_id": "version:v_clean1",
                "value_hash": "a" * 64,
            }
        ]
        archive.writestr("state/clean_before.jsonl", "\n".join(json.dumps(leaf) for leaf in leaves))
        archive.writestr("state/clean_after.jsonl", "\n".join(json.dumps(leaf) for leaf in leaves))


def test_rb_check_passes_honest_fixture_and_uses_d00_28_stopwatch(tmp_path: Path) -> None:
    bundle = tmp_path / "honest.zip"
    _write_bundle(bundle)

    report = check_bundle(bundle)

    assert report.verdict == "pass"
    assert report.checks[0].result == "pass"
    assert report.checks[1].result == "pass"
    assert report.stopwatch["identify_seconds"] == 22.0
    assert report.stopwatch["contain_seconds"] == 23.0
    assert report.stopwatch["repair_seconds"] == 16.0


def test_rb_check_fails_when_a_damage_member_is_unaccounted(tmp_path: Path) -> None:
    bundle = tmp_path / "broken.zip"
    _write_bundle(bundle, broken="missing-member")

    report = check_bundle(bundle)

    assert report.verdict == "fail"
    assert report.checks[0].result == "fail"
    assert "unaccounted" in report.checks[0].detail


def test_rb_check_fails_when_a_damage_member_is_overclaimed(tmp_path: Path) -> None:
    bundle = tmp_path / "overclaim.zip"
    _write_bundle(bundle, broken="overclaim")

    report = check_bundle(bundle)

    assert report.verdict == "fail"
    assert report.checks[0].result == "fail"
    assert "overclaimed" in report.checks[0].detail


def test_rb_check_fails_when_clean_root_changes(tmp_path: Path) -> None:
    bundle = tmp_path / "broken-clean.zip"
    _write_bundle(bundle, broken="roots")

    report = check_bundle(bundle)

    assert report.checks[0].result == "fail"
    assert report.checks[1].result == "fail"


def test_rb_check_cli_prints_seed_checks_and_json(tmp_path: Path, capsys: object) -> None:
    bundle = tmp_path / "cli.zip"
    output = tmp_path / "report.json"
    _write_bundle(bundle)

    assert main([str(bundle), "--json", str(output)]) == 0
    text = capsys.readouterr().out
    assert "Check A" in text
    assert "Check B" in text
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["verdict"] == "pass"
    assert len(report["checks"]) == 2
