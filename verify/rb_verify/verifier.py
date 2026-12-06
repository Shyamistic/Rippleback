"""Run the eight independent receipt checks."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Literal

from .bundle import Bundle, BundleError
from .canonical import sha256_jcs
from .chain import ChainView, check_chain
from .closure import Attribution, closure
from .freshness import evaluate as evaluate_freshness
from .invariants import State, build_state, evaluate
from .merkle import leaf_key, merkle_root
from .models import CheckResult, JsonObject, VerificationReport
from .signature import check_signature

VERSION = "0.1.0"


def verify_bundle(
    bundle: Bundle,
    cli_pubkey: str,
    *,
    witness: list[JsonObject] | None = None,
    bank_statement: JsonObject | None = None,
    run_twin: bool = False,
    strict_warnings: bool = False,
    witness_pubkey: str | None = None,
    current_head: str | None = None,
    fresh_from_witness: bool = False,
    max_lag: int = 0,
) -> VerificationReport:
    """Verify a loaded bundle without consulting a gateway or project package."""
    try:
        receipt = bundle.json("receipt.json")
    except BundleError as exc:
        return _unreadable(bundle.bundle_id, exc.code, exc.detail)
    warnings: list[str] = []
    checkpoints = (
        witness
        if witness is not None
        else _json_lines_optional(bundle, "witness/checkpoints.jsonl")
    )
    chain_result, chain_view = check_chain(
        bundle, receipt, checkpoints, witness_pubkey, from_host=witness is not None
    )
    if checkpoints and witness_pubkey is None:
        warnings.append("witness key not pinned")

    signature_result = check_signature(bundle, receipt, cli_pubkey)
    closure_result = _check_closure(bundle, receipt, chain_view)
    merkle_result = _check_clean_set(bundle, receipt)
    accounting_result = _check_accounting(receipt, chain_view.events)
    bank_result = _check_bank(bundle, receipt, chain_view, bank_statement)
    invariant_result = _check_invariants(bundle, receipt)
    twin_result = _check_twin(bundle, receipt, run_twin)
    checks = [
        chain_result,
        signature_result,
        closure_result,
        merkle_result,
        accounting_result,
        bank_result,
        invariant_result,
        twin_result,
    ]
    freshness: JsonObject = {"requested": False, "result": "skipped"}
    if current_head is not None or fresh_from_witness:
        log_range = receipt.get("log_range")
        first = log_range.get("from_seq") if isinstance(log_range, dict) else None
        freshness = evaluate_freshness(
            receipt,
            chain_view,
            bundle.metadata.get("gateway_id"),
            chain_ok=chain_result.result != "fail",
            current_head=current_head,
            from_witness=fresh_from_witness,
            witness=witness,
            witness_pubkey=witness_pubkey,
            max_lag=max_lag,
            from_seq=first if isinstance(first, int) else None,
        )
    failed = any(check.result == "fail" for check in checks) or freshness["result"] == "fail"
    if strict_warnings and warnings:
        failed = True
    verdict: Literal["pass", "fail"] = "fail" if failed else "pass"
    return VerificationReport(
        bundle_id=bundle.bundle_id,
        verdict=verdict,
        checks=checks,
        warnings=warnings,
        verifier_version=VERSION,
        checked_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        freshness=freshness,
    )


def _check_closure(bundle: Bundle, receipt: JsonObject, chain_view: ChainView) -> CheckResult:
    roots = receipt.get("roots")
    damage_set = receipt.get("damage_set")
    if not isinstance(roots, list) or not isinstance(damage_set, dict):
        return CheckResult(
            3, "closure", "fail", "receipt closure fields are incomplete", "E_DAMAGE_SET_MISMATCH"
        )
    root_refs: list[str] = []
    for item in roots:
        if isinstance(item, dict) and isinstance(item.get("ref"), str):
            root_refs.append(item["ref"])
    repair_epoch = receipt.get("repair_epoch")
    if not isinstance(repair_epoch, int):
        return CheckResult(3, "closure", "fail", "repair_epoch is missing", "E_SOUNDNESS_MISMATCH")
    events = [
        event
        for event in chain_view.events
        if (event.get("epoch", 0) if isinstance(event.get("epoch", 0), int) else 0) < repair_epoch
    ]
    try:
        versions = bundle.json_lines("state/versions.jsonl")
    except BundleError as exc:
        return CheckResult(3, "closure", "fail", exc.detail, exc.code)
    expected = closure(root_refs, events, versions)
    members = damage_set.get("members")
    if not isinstance(members, list):
        return CheckResult(
            3, "closure", "fail", "receipt damage members are missing", "E_DAMAGE_SET_MISMATCH"
        )
    actual: dict[str, JsonObject] = {}
    duplicates: list[str] = []
    for member in members:
        if not isinstance(member, dict) or not isinstance(member.get("ref"), str):
            return CheckResult(
                3,
                "closure",
                "fail",
                "receipt has an invalid damage member",
                "E_DAMAGE_SET_MISMATCH",
            )
        ref = member["ref"]
        if ref in actual:
            duplicates.append(ref)
        actual[ref] = member
    expected_refs = set(expected.members)
    actual_refs = set(actual)
    missing = sorted(expected_refs - actual_refs)
    extra = sorted(actual_refs - expected_refs)
    wrong = [
        ref
        for ref in sorted(expected_refs & actual_refs)
        if not _member_matches(actual[ref], expected.members[ref])
    ]
    if (
        missing
        or extra
        or wrong
        or duplicates
        or damage_set.get("damage_set_hash") != expected.damage_set_hash
    ):
        detail = f"{len(extra)} extra, {len(missing)} missing"
        if wrong:
            detail += f", {len(wrong)} attribution mismatches"
        return CheckResult(
            3,
            "closure",
            "fail",
            detail,
            "E_DAMAGE_SET_MISMATCH",
            {"extra": extra, "missing": missing, "wrong": wrong},
        )
    soundness = receipt.get("soundness")
    if not isinstance(soundness, dict):
        return CheckResult(
            3, "closure", "fail", "soundness block is missing", "E_SOUNDNESS_MISMATCH"
        )
    added = sorted(
        item["ref"]
        for item in roots
        if isinstance(item, dict)
        and item.get("named_by") == "repair_extension"
        and isinstance(item.get("ref"), str)
    )
    channels = receipt.get("unmediated_channels", [])
    observed_unmediated = (
        any(isinstance(item, dict) and item.get("observed") is True for item in channels)
        if isinstance(channels, list)
        else False
    )
    extends = [
        event
        for event in chain_view.events
        if event.get("kind") == "repair_step"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("step") == "extend"
        and event["payload"].get("incident_id") == receipt.get("incident_id")
        and isinstance(event["payload"].get("round"), int)
    ]
    rounds = max((event["payload"]["round"] for event in extends), default=0)
    targets = sorted(
        event["payload"].get("target")
        for event in extends
        if isinstance(event["payload"].get("target"), str)
    )
    if (
        soundness.get("class") != ("unclaimed" if observed_unmediated else "commission")
        or not _implicit_channels_listed(receipt, chain_view.events)
        or soundness.get("r5_fired") != bool(added)
        or sorted(soundness.get("r5_added_roots", [])) != added
        or soundness.get("r5_rounds") != rounds
        or targets != added
    ):
        return CheckResult(
            3,
            "closure",
            "fail",
            "receipt soundness disagrees with roots and log",
            "E_SOUNDNESS_MISMATCH",
        )
    return CheckResult(3, "closure", "pass", f"closure matches {len(expected.members)} members")


def _member_matches(value: JsonObject, expected: Attribution) -> bool:
    if value.get("rule") != expected.rule:
        return False
    via = value.get("via")
    if expected.via_from is None:
        if via is not None:
            return False
    elif (
        not isinstance(via, dict)
        or via.get("from") != expected.via_from
        or via.get("event_seq") != expected.via_seq
    ):
        return False
    if value.get("refinement") != expected.refinement:
        return False
    return bool(value.get("fault_only", False)) == expected.fault_only


def _check_clean_set(bundle: Bundle, receipt: JsonObject) -> CheckResult:
    try:
        before = bundle.json_lines("state/clean_before.jsonl")
        after = bundle.json_lines("state/clean_after.jsonl")
    except BundleError as exc:
        return CheckResult(4, "clean_set", "fail", exc.detail, exc.code)
    clean = receipt.get("clean_set_merkle")
    damage = receipt.get("damage_set")
    if not isinstance(clean, dict) or not isinstance(damage, dict):
        return CheckResult(
            4, "clean_set", "fail", "receipt clean-set fields are incomplete", "E_MERKLE_MISMATCH"
        )
    try:
        before_keys = [leaf_key(leaf) for leaf in before]
        after_keys = [leaf_key(leaf) for leaf in after]
        root_before = merkle_root(before)
        root_after = merkle_root(after)
    except (TypeError, ValueError) as exc:
        return CheckResult(4, "clean_set", "fail", str(exc), "E_MERKLE_MISMATCH")
    if before_keys != after_keys:
        return CheckResult(
            4,
            "clean_set",
            "fail",
            "clean leaf sets differ before and after repair",
            "E_CLEAN_SET_CHANGED",
        )
    if len(before) != clean.get("leaf_count"):
        return CheckResult(
            4, "clean_set", "fail", "clean leaf count disagrees with receipt", "E_MERKLE_MISMATCH"
        )
    if root_before != clean.get("root_before") or root_after != clean.get("root_after"):
        return CheckResult(
            4, "clean_set", "fail", "clean Merkle root disagrees with receipt", "E_MERKLE_MISMATCH"
        )
    member_refs = {item.get("ref") for item in damage.get("members", []) if isinstance(item, dict)}
    damaged_keys = {
        line.get("record_key")
        for line in bundle.json_lines("state/versions.jsonl")
        if line.get("version_id") in member_refs
    }
    repair_created_keys = {
        line.get("record_key")
        for line in bundle.json_lines("state/versions.jsonl")
        if isinstance(line.get("epoch"), int) and line["epoch"] >= 1
    }
    contaminated = [
        record_key
        for record_key, version_id, _ in before_keys
        if version_id in member_refs
        or record_key in damaged_keys
        or record_key in repair_created_keys
    ]
    if contaminated:
        return CheckResult(
            4,
            "clean_set",
            "fail",
            "clean leaves contain damaged versions",
            "E_CLEAN_SET_CONTAMINATED",
            {"contaminated": contaminated},
        )
    concurrent_error = _concurrent_keys_error(
        bundle,
        clean,
        {str(k[0]) for k in after_keys},
        damaged_keys,
        repair_created_keys,
        receipt.get("incident_id"),
    )
    if concurrent_error is not None:
        return CheckResult(4, "clean_set", "fail", concurrent_error, "E_CLEAN_SET_CHANGED")
    state_hash_error = _clean_state_hash_error(bundle, before)
    if state_hash_error is not None:
        return CheckResult(4, "clean_set", "fail", state_hash_error, "E_MERKLE_MISMATCH")
    try:
        repaired = bundle.json_lines("state/repaired_after.jsonl")
    except BundleError as exc:
        return CheckResult(4, "clean_set", "fail", exc.detail, exc.code)
    repaired_record_keys: set[str] = {
        value for line in repaired if isinstance(value := line.get("record_key"), str)
    }
    clean_record_keys: set[str] = {
        value for line in before if isinstance(value := line.get("record_key"), str)
    }
    overlap = sorted(repaired_record_keys & clean_record_keys)
    if overlap:
        return CheckResult(
            4,
            "clean_set",
            "fail",
            "clean and repaired sets contain the same record key",
            "E_CLEAN_SET_CONTAMINATED",
            {"contaminated": overlap},
        )
    repaired_meta = receipt.get("repaired_set_merkle")
    if not isinstance(repaired_meta, dict):
        return CheckResult(
            4, "clean_set", "fail", "repaired Merkle metadata is missing", "E_MERKLE_MISMATCH"
        )
    try:
        repaired_root = merkle_root(repaired)
        repaired_error = _clean_state_hash_error(bundle, repaired)
    except (TypeError, ValueError) as exc:
        return CheckResult(4, "clean_set", "fail", str(exc), "E_MERKLE_MISMATCH")
    if len(repaired) != repaired_meta.get("leaf_count") or repaired_root != repaired_meta.get(
        "root"
    ):
        return CheckResult(
            4,
            "clean_set",
            "fail",
            "repaired Merkle root disagrees with receipt",
            "E_MERKLE_MISMATCH",
        )
    if repaired_error is not None:
        return CheckResult(4, "clean_set", "fail", repaired_error, "E_MERKLE_MISMATCH")
    return CheckResult(4, "clean_set", "pass", f"{len(before)} clean leaves unchanged")


def _concurrent_keys_error(
    bundle: Bundle,
    clean: JsonObject,
    clean_keys: set[str],
    damaged_keys: set[object],
    repair_created_keys: set[object],
    incident_id: object = None,
) -> str | None:
    """Concurrent keys (bundle.md section 4, decision D00-62): a clean record key that a clean
    lane wrote after the incident's fence was installed is left out of the clean sets and listed
    in `clean_set_merkle.concurrent_keys`. The verifier derives the set itself and requires that
    the list equals it, and that no other clean key is missing from the sets. A receipt without
    the field predates the rule and is not checked here."""
    listed = clean.get("concurrent_keys")
    if listed is None:
        return None
    if not isinstance(listed, list) or not all(isinstance(key, str) for key in listed):
        return "concurrent_keys is not a list of record keys"
    try:
        versions = bundle.json_lines("state/versions.jsonl")
        events = bundle.json_lines("events.jsonl")
    except BundleError as exc:
        return exc.detail
    installs = [
        event
        for event in events
        if event.get("kind") == "fence"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("operation") == "install"
        and event["payload"].get("incident_id") == incident_id  # a ledger can hold several
    ]
    if not installs:
        return "the bundle has no fence install event to date the concurrent writes from"
    cutoff = installs[0]["payload"].get("cutoff_seq")
    if not isinstance(cutoff, int):
        return "the fence install event has no cutoff_seq"
    all_keys: set[str] = set()
    written_after: set[str] = set()
    for line in versions:
        key = line.get("record_key")
        if not isinstance(key, str):
            continue
        all_keys.add(key)
        seq = line.get("writer_event_seq")
        if isinstance(seq, int) and seq > cutoff:
            written_after.add(key)
    derived = sorted(written_after - damaged_keys - repair_created_keys)
    if sorted(listed) != derived:
        return "the listed concurrent keys differ from the clean keys written after the fence"
    expected = all_keys - damaged_keys - repair_created_keys - set(derived)
    if clean_keys != expected:
        extra, missing = sorted(clean_keys - expected), sorted(expected - clean_keys)
        return (
            f"the clean sets differ from the clean keys: extra {extra[:3]}, missing {missing[:3]}"
        )
    return None


def _clean_state_hash_error(bundle: Bundle, leaves: list[JsonObject]) -> str | None:
    try:
        versions = bundle.json_lines("state/versions.jsonl")
    except BundleError as exc:
        return exc.detail
    by_id = {
        line.get("version_id"): line for line in versions if isinstance(line.get("version_id"), str)
    }
    for leaf in leaves:
        version_id = leaf.get("version_id")
        value_hash = leaf.get("value_hash")
        version = by_id.get(version_id)
        if version is None or version.get("value_hash") != value_hash:
            return f"clean leaf is absent or has a different value hash: {version_id}"
        if sha256_jcs(version.get("value")) != value_hash:
            return f"state value hash mismatch for clean version {version_id}"
    return None


def _implicit_starts(events: Sequence[Any]) -> list[tuple[str, str]]:
    """(task reference, agent id) of every `task_start` with `payload.mode` implicit."""
    starts: list[tuple[str, str]] = []
    for event in events:
        payload = event.get("payload")
        if (
            event.get("kind") == "task_start"
            and isinstance(payload, dict)
            and payload.get("mode") == "implicit"
            and isinstance(event.get("task_id"), str)
        ):
            starts.append((f"task:{event['task_id']}", str(event.get("agent_id"))))
    return starts


def _implicit_channels_listed(receipt: JsonObject, events: Sequence[Any]) -> bool:
    """bundle.md section 7.4: both external_app channels, observed, for every implicit agent."""
    channels = receipt.get("unmediated_channels", [])
    listed = {
        (item.get("channel"), item.get("component"), item.get("assumption"))
        for item in (channels if isinstance(channels, list) else [])
        if isinstance(item, dict) and item.get("observed") is True
    }
    return all(
        (channel, agent, assumption) in listed
        for _, agent in _implicit_starts(events)
        for channel, assumption in (
            ("external_app.model_calls", "A1"),
            ("external_app.internal_state", "A2"),
        )
    )


NOT_REDONE_NOTE_PREFIX = "not redone: "


def _implicit_task_problem(receipt: JsonObject, events: Sequence[Any]) -> str | None:
    """bundle.md section 7.1, implicit tasks: the first thing wrong, or None."""
    implicit = {ref for ref, _ in _implicit_starts(events)}
    not_redone: set[Any] = set()
    for item in receipt["tasks"]:
        if not isinstance(item, dict):
            continue
        ref, disposition = item.get("ref"), item.get("disposition")
        if ref in implicit:
            note = item.get("note")
            if (
                disposition != "not_redone"
                or item.get("redo_task") is not None
                or item.get("as_of_seq") is not None
                or not isinstance(note, str)
                or not note
            ):
                return f"implicit task {ref} must be not_redone with a note and no redo"
        elif disposition == "not_redone":
            note = item.get("note")
            if (
                item.get("redo_task") is not None
                or item.get("as_of_seq") is not None
                or not isinstance(note, str)
                or not note.startswith(NOT_REDONE_NOTE_PREFIX)
                or note == NOT_REDONE_NOTE_PREFIX
            ):
                return (
                    f"task {ref} is marked not_redone without a reason: its note must be "
                    f"'{NOT_REDONE_NOTE_PREFIX}<why>' and it has no redo"
                )
            not_redone.add(ref)
    for event in events:
        payload = event.get("payload")
        if (
            event.get("kind") == "repair_step"
            and isinstance(payload, dict)
            and payload.get("step") == "redo_task"
            and payload.get("target") in implicit | not_redone
        ):
            return f"the log redoes task {payload.get('target')}, which is not_redone"
    return None


EXTERNAL_DEPENDENT_WHY = "depends on the output of an external task the owner must re-run"


def _external_dependent_problem(receipt: JsonObject, events: Sequence[Any]) -> str | None:
    """bundle.md section 7.1, tasks that depend on an external task: the first problem, or None."""
    damage = receipt["damage_set"]
    members = {m.get("ref") for m in damage["members"] if isinstance(m, dict)}
    entries = [
        item
        for item in receipt["open_items"]
        if isinstance(item, dict) and item.get("why") == EXTERNAL_DEPENDENT_WHY
    ]
    if not entries:
        return None
    redone = {
        event["payload"].get("target")
        for event in events
        if event.get("kind") == "repair_step"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("step") == "redo_task"
    }
    listed = {item.get("ref") for item in receipt["tasks"] if isinstance(item, dict)}
    for item in entries:
        ref = item.get("ref")
        if not isinstance(ref, str) or not ref.startswith("task:") or ref not in members:
            return f"open item {ref} is not a task of the damage set"
        if ref in redone or ref in listed:
            return f"task {ref} depends on an external task but is redone or listed in tasks"
        if item.get("approval") != "not_required":
            return f"open item {ref} must have approval not_required"
    if not _implicit_starts(events):
        return "an external dependent is listed but the log has no implicit task"
    return None


def _check_accounting(receipt: JsonObject, events: Sequence[Any] = ()) -> CheckResult:
    damage = receipt.get("damage_set")
    if not isinstance(damage, dict) or not isinstance(damage.get("members"), list):
        return CheckResult(5, "accounting", "fail", "damage set is missing", "E_MEMBER_UNACCOUNTED")
    damage_refs: list[str] = []
    for item in damage["members"]:
        if isinstance(item, dict) and isinstance(item.get("ref"), str):
            damage_refs.append(item["ref"])
    if len(damage_refs) != len(set(damage_refs)):
        return CheckResult(
            5,
            "accounting",
            "fail",
            "damage set contains duplicate members",
            "E_MEMBER_DOUBLE_CLAIMED",
        )
    categories: list[tuple[str, str]] = []
    for key in ("restored_versions", "effects", "tasks", "open_items"):
        values = receipt.get(key)
        if not isinstance(values, list):
            return CheckResult(5, "accounting", "fail", f"{key} is missing", "E_MEMBER_UNACCOUNTED")
        for value in values:
            if not isinstance(value, dict):
                return CheckResult(
                    5, "accounting", "fail", f"invalid entry in {key}", "E_MEMBER_UNACCOUNTED"
                )
            ref_key = "tainted_version" if key == "restored_versions" else "ref"
            ref = value.get(ref_key)
            if not isinstance(ref, str):
                return CheckResult(
                    5, "accounting", "fail", f"invalid reference in {key}", "E_MEMBER_UNACCOUNTED"
                )
            categories.append((ref, key))
    seen: dict[str, list[str]] = {}
    for ref, category in categories:
        seen.setdefault(ref, []).append(category)
    damage_ref_set = set(damage_refs)
    unknown = sorted(ref for ref in seen if ref not in damage_ref_set)
    duplicate = sorted(ref for ref, owners in seen.items() if len(owners) > 1)
    missing = sorted(ref for ref in damage_refs if ref not in seen)
    if duplicate or unknown:
        detail = f"double-claimed={duplicate}" if duplicate else f"non-member claim={unknown}"
        return CheckResult(5, "accounting", "fail", detail, "E_MEMBER_DOUBLE_CLAIMED")
    if missing:
        return CheckResult(
            5,
            "accounting",
            "fail",
            f"unaccounted members: {missing}",
            "E_MEMBER_UNACCOUNTED",
            {"missing": missing},
        )
    counts = receipt.get("counts")
    if not isinstance(counts, dict):
        return CheckResult(5, "accounting", "fail", "counts block is missing", "E_COUNT_MISMATCH")
    expected_counts = {
        "damage_set": len(damage_refs),
        "restored": sum(
            item.get("mode") in {"restore", "tombstone"}
            for item in receipt["restored_versions"]
            if isinstance(item, dict)
        ),
        "rederived": sum(
            item.get("mode") == "rederive"
            for item in receipt["restored_versions"]
            if isinstance(item, dict)
        ),
        "effects_cancelled": sum(
            item.get("action") == "cancelled"
            for item in receipt["effects"]
            if isinstance(item, dict)
        ),
        "effects_compensated": sum(
            item.get("action") == "compensated"
            for item in receipt["effects"]
            if isinstance(item, dict)
        ),
        "tasks_redone": sum(
            item.get("disposition") == "redone"
            for item in receipt["tasks"]
            if isinstance(item, dict)
        ),
        "tasks_cancelled": sum(
            item.get("disposition") == "cancelled"
            for item in receipt["tasks"]
            if isinstance(item, dict)
        ),
        "open_items": len(receipt["open_items"]),
    }
    problem = _implicit_task_problem(receipt, events)
    if problem is not None:
        return CheckResult(5, "accounting", "fail", problem, "E_IMPLICIT_TASK")
    problem = _external_dependent_problem(receipt, events)
    if problem is not None:
        return CheckResult(5, "accounting", "fail", problem, "E_EXTERNAL_DEPENDENT")
    not_redone = sum(
        item.get("disposition") == "not_redone"
        for item in receipt["tasks"]
        if isinstance(item, dict)
    )
    if not_redone or "tasks_not_redone" in counts:
        expected_counts["tasks_not_redone"] = not_redone
    clean = receipt.get("clean_set_merkle")
    expected_counts["clean_versions_untouched"] = (
        clean.get("leaf_count") if isinstance(clean, dict) else -1
    )
    mismatches = [key for key, value in expected_counts.items() if counts.get(key) != value]
    if mismatches:
        return CheckResult(
            5, "accounting", "fail", f"count mismatch: {mismatches}", "E_COUNT_MISMATCH"
        )
    return CheckResult(
        5, "accounting", "pass", f"all {len(damage_refs)} damage members accounted for"
    )


def _check_bank(
    bundle: Bundle,
    receipt: JsonObject,
    chain_view: ChainView,
    external_statement: JsonObject | None,
) -> CheckResult:
    try:
        statement = (
            external_statement
            if external_statement is not None
            else bundle.json("bank/statement.json")
        )
    except BundleError as exc:
        return CheckResult(6, "bank", "fail", exc.detail, "E_BANK_MISMATCH")
    entries = statement.get("entries") if isinstance(statement, dict) else None
    effects = receipt.get("effects")
    if not isinstance(entries, list) or not isinstance(effects, list):
        return CheckResult(
            6, "bank", "fail", "bank statement or receipt effects are missing", "E_BANK_MISMATCH"
        )
    submitted: dict[str, JsonObject] = {}
    duplicate_keys: set[str] = set()
    repair_key_pattern = re.compile(
        rf"^rb-repair:{re.escape(str(receipt.get('incident_id')))}:{re.escape(str(receipt.get('repair_epoch')))}:[^:]+:[1-9][0-9]*$"
    )
    for event in chain_view.events:
        if event.get("kind") != "effect_submit":
            continue
        payload = event.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("idempotency_key"), str):
            key = payload["idempotency_key"]
            if key in submitted:
                duplicate_keys.add(key)
            submitted[key] = payload
    if duplicate_keys:
        return CheckResult(
            6, "bank", "fail", "duplicate effect idempotency key", "E_IDEMPOTENCY_KEY"
        )
    redo_originals: dict[str, str] = {}
    for event in chain_view.events:
        if event.get("kind") != "task_start" or not isinstance(event.get("payload"), dict):
            continue
        payload = event["payload"]
        task = payload.get("task")
        redo_of = payload.get("redo_of")
        if isinstance(task, str) and isinstance(redo_of, str):
            redo_originals[task.removeprefix("task:")] = redo_of.removeprefix("task:")
    redo_tasks: set[str] = set()
    for event in chain_view.events:
        if event.get("kind") == "repair_step" and isinstance(event.get("payload"), dict):
            payload = event["payload"]
            if payload.get("step") == "redo_task" and isinstance(payload.get("redo_task"), str):
                redo_tasks.add(payload["redo_task"].removeprefix("task:"))
    redo_ordinals: dict[str, int] = {}
    for event in chain_view.events:
        if event.get("kind") != "effect_submit" or not isinstance(event.get("task_id"), str):
            continue
        task_id = event["task_id"]
        payload = event.get("payload")
        if task_id in redo_tasks and isinstance(payload, dict):
            key = payload.get("idempotency_key")
            redo_ordinals[task_id] = redo_ordinals.get(task_id, 0) + 1
            original_id = redo_originals.get(task_id)
            if original_id is None:
                return CheckResult(
                    6,
                    "bank",
                    "fail",
                    f"redo task has no original task: {task_id}",
                    "E_IDEMPOTENCY_KEY",
                )
            expected_key = f"rb-repair:{receipt.get('incident_id')}:{receipt.get('repair_epoch')}:{original_id}:{redo_ordinals[task_id]}"
            if key != expected_key or not repair_key_pattern.fullmatch(str(key)):
                return CheckResult(
                    6,
                    "bank",
                    "fail",
                    f"wrong redo idempotency key for task:{task_id}",
                    "E_IDEMPOTENCY_KEY",
                )
    for effect in effects:
        if not isinstance(effect, dict):
            return CheckResult(6, "bank", "fail", "invalid receipt effect", "E_BANK_MISMATCH")
        external_ref = effect.get("external_ref")
        if isinstance(external_ref, str):
            match = next(
                (
                    entry
                    for entry in entries
                    if isinstance(entry, dict) and entry.get("bank_ref") == external_ref
                ),
                None,
            )
            if match is None or not _bank_matches_effect(match, effect):
                return CheckResult(
                    6,
                    "bank",
                    "fail",
                    f"bank entry does not match {external_ref}",
                    "E_BANK_MISMATCH",
                )
        idempotency_key = effect.get("idempotency_key")
        if isinstance(idempotency_key, str) and idempotency_key not in submitted:
            return CheckResult(
                6,
                "bank",
                "fail",
                f"effect was never submitted: {idempotency_key}",
                "E_BANK_MISMATCH",
            )
        compensation_ref = effect.get("compensating_external_ref")
        if isinstance(compensation_ref, str):
            expected_comp_key = f"rb-comp:{receipt.get('incident_id')}:{receipt.get('repair_epoch')}:{str(effect.get('ref', ''))[7:]}"
            compensation = next(
                (
                    entry
                    for entry in entries
                    if isinstance(entry, dict) and entry.get("bank_ref") == compensation_ref
                ),
                None,
            )
            if (
                compensation is None
                or compensation.get("refund_of") != external_ref
                or compensation.get("idempotency_key") != expected_comp_key
            ):
                return CheckResult(
                    6,
                    "bank",
                    "fail",
                    f"missing or wrongly keyed compensation for {external_ref}",
                    "E_COMPENSATION_MISSING" if compensation is None else "E_IDEMPOTENCY_KEY",
                )
    for entry in entries:
        if isinstance(entry, dict) and entry.get("kind") == "payout":
            key = entry.get("idempotency_key")
            if not isinstance(key, str) or key not in submitted:
                return CheckResult(
                    6,
                    "bank",
                    "fail",
                    "statement contains an unsubmitted payout",
                    "E_BANK_EXTRA_ENTRY",
                )
    return CheckResult(6, "bank", "pass", f"statement reconciles {len(entries)} entries")


def _bank_matches_effect(entry: JsonObject, effect: JsonObject) -> bool:
    return all(
        entry.get(field) == effect.get(field)
        for field in ("idempotency_key", "amount_minor", "currency")
    )


def _check_invariants(bundle: Bundle, receipt: JsonObject) -> CheckResult:
    try:
        versions = bundle.json_lines("state/versions.jsonl")
        definitions = bundle.json("state/invariants.json")
    except BundleError as exc:
        return CheckResult(7, "invariants", "fail", exc.detail, "E_INVARIANT_FAILED")
    state: State = build_state(versions)
    if state.hash_errors:
        return CheckResult(7, "invariants", "fail", state.hash_errors[0], "E_INVARIANT_FAILED")
    definitions_value = definitions.get("invariants")
    if not isinstance(definitions_value, list):
        return CheckResult(
            7, "invariants", "fail", "invariants.json has no invariants list", "E_INVARIANT_FAILED"
        )
    receipt_values = receipt.get("invariants")
    if not isinstance(receipt_values, list):
        return CheckResult(
            7, "invariants", "fail", "receipt invariants are missing", "E_INVARIANT_DISAGREES"
        )
    receipt_by_id = {
        value.get("id"): value
        for value in receipt_values
        if isinstance(value, dict) and isinstance(value.get("id"), str)
    }
    if len(receipt_values) != len(receipt_by_id):
        return CheckResult(
            7,
            "invariants",
            "fail",
            "receipt has an extra or duplicate invariant",
            "E_INVARIANT_DISAGREES",
        )
    for definition in definitions_value:
        if not isinstance(definition, dict) or not isinstance(definition.get("id"), str):
            return CheckResult(
                7, "invariants", "fail", "invalid invariant definition", "E_INVARIANT_FAILED"
            )
        invariant_id = definition["id"]
        expected_result, detail = evaluate(definition, state.rows)
        recorded = receipt_by_id.get(invariant_id)
        if not isinstance(recorded, dict) or recorded.get("result") != expected_result:
            return CheckResult(
                7,
                "invariants",
                "fail",
                f"receipt disagrees for {invariant_id}",
                "E_INVARIANT_DISAGREES",
            )
        if expected_result != "pass":
            return CheckResult(
                7, "invariants", "fail", f"{invariant_id}: {detail}", "E_INVARIANT_FAILED"
            )
    if len(receipt_by_id) != len(definitions_value):
        return CheckResult(
            7,
            "invariants",
            "fail",
            "receipt has an extra or duplicate invariant",
            "E_INVARIANT_DISAGREES",
        )
    return CheckResult(7, "invariants", "pass", f"{len(definitions_value)} invariants pass")


def _check_twin(bundle: Bundle, receipt: JsonObject, run_twin: bool) -> CheckResult:
    if not run_twin:
        return CheckResult(8, "twin", "skipped", "twin check not requested")
    if "twin/twin_manifest.json" not in bundle.files or "twin/twin_state.jsonl" not in bundle.files:
        return CheckResult(8, "twin", "skipped", "no twin/ in bundle")
    try:
        manifest = bundle.json("twin/twin_manifest.json")
        twin_lines = bundle.json_lines("twin/twin_state.jsonl")
        versions = bundle.json_lines("state/versions.jsonl")
    except BundleError as exc:
        return CheckResult(8, "twin", "fail", exc.detail, "E_TWIN_MISMATCH")
    repaired = _post_repair_live_state(versions)
    twin = {
        line["record_key"]: line for line in twin_lines if isinstance(line.get("record_key"), str)
    }
    comparison = manifest.get("comparison")
    if comparison not in {"exact", "distributional"}:
        return CheckResult(8, "twin", "fail", "invalid twin comparison", "E_TWIN_MISMATCH")
    fields = manifest.get("compare_fields", {})
    differences: list[str] = []
    classes: dict[str, str] = {}
    clean_keys = {line.get("record_key") for line in bundle.json_lines("state/clean_after.jsonl")}
    restored = receipt.get("restored_versions", [])
    restored_keys = {
        item.get("record_key")
        for item in restored
        if isinstance(item, dict) and item.get("mode") in {"restore", "tombstone"}
    }
    rederived_keys = {
        item.get("record_key")
        for item in restored
        if isinstance(item, dict) and item.get("mode") == "rederive"
    }
    rederived_keys.update(
        line.get("record_key")
        for line in versions
        if isinstance(line.get("record_key"), str)
        and isinstance(line.get("epoch"), int)
        and line["epoch"] >= 1
        and line.get("record_key") not in restored_keys
    )
    for key in sorted(set(repaired) | set(twin)):
        cls = (
            "clean"
            if key in clean_keys
            else "restored"
            if key in restored_keys
            else "rederived"
            if key in rederived_keys
            else "twin_only"
        )
        classes[key] = cls
        left, right = repaired.get(key), twin.get(key)
        if comparison == "distributional" and cls in {"rederived", "twin_only"}:
            table = (left or right or {}).get("table")
            selected = fields.get(table) if isinstance(fields, dict) else None
            lv = (
                {
                    field: (left or {}).get("value", {}).get(field)
                    if isinstance(field, str)
                    else None
                    for field in selected
                }
                if isinstance(selected, list)
                else (left or {}).get("value")
            )
            rv = (
                {
                    field: (right or {}).get("value", {}).get(field)
                    if isinstance(field, str)
                    else None
                    for field in selected
                }
                if isinstance(selected, list)
                else (right or {}).get("value")
            )
            differs = sha256_jcs(lv) != sha256_jcs(rv)
        else:
            differs = (left or {}).get("value_hash") != (right or {}).get("value_hash")
        if differs:
            differences.append(key)
    if comparison == "exact":
        allowed = 0
        n = len(set(repaired) | set(twin))
    else:
        if manifest.get("llm_replay_cache") is not True:
            return CheckResult(8, "twin", "skipped", "distributional twin has no replay cache")
        p = manifest.get("self_disagreement")
        if not isinstance(p, (int, float)) or isinstance(p, bool):
            return CheckResult(
                8, "twin", "fail", "distributional twin has no self_disagreement", "E_TWIN_MISMATCH"
            )
        p_decimal = Decimal(str(p))
        n = sum(cls in {"rederived", "twin_only"} for cls in classes.values())
        allowed = max(
            0,
            int(
                (Decimal(n) * p_decimal / Decimal("0.05")).to_integral_value(rounding=ROUND_CEILING)
            )
            - 1,
        )
        if any(classes[key] in {"clean", "restored"} for key in differences):
            allowed = -1
    receipt_twin = receipt.get("twin")
    if not isinstance(receipt_twin, dict) or receipt_twin.get("differing_record_keys") != len(
        differences
    ):
        return CheckResult(8, "twin", "fail", "receipt twin counts disagree", "E_TWIN_MISMATCH")
    if len(differences) > allowed:
        return CheckResult(
            8,
            "twin",
            "fail",
            f"{len(differences)} twin differences exceed tolerance {allowed}",
            "E_TWIN_MISMATCH",
            {"differences": differences},
        )
    if comparison == "distributional" and allowed >= n:
        return CheckResult(8, "twin", "warn", "tolerance admits every rederived key")
    return CheckResult(8, "twin", "pass", f"twin comparison has {len(differences)} differences")


def _post_repair_live_state(versions: list[JsonObject]) -> dict[str, JsonObject]:
    latest: dict[str, JsonObject] = {}
    for version in versions:
        record_key = version.get("record_key")
        if not isinstance(record_key, str) or version.get("status") not in {"live", "rederived"}:
            continue
        previous = latest.get(record_key)
        seq_no = version.get("seq_no")
        previous_seq_no = previous.get("seq_no") if previous is not None else None
        if not isinstance(seq_no, int) or (
            isinstance(previous_seq_no, int) and seq_no < previous_seq_no
        ):
            continue
        latest[record_key] = version
    return {key: value for key, value in latest.items() if value.get("value") is not None}


def _json_lines_optional(bundle: Bundle, name: str) -> list[JsonObject]:
    if name not in bundle.files:
        return []
    try:
        return bundle.json_lines(name)
    except BundleError:
        return []


def _unreadable(bundle_id: str, code: str, detail: str) -> VerificationReport:
    return VerificationReport(
        bundle_id=bundle_id,
        verdict="unreadable",
        checks=[],
        warnings=[f"{code}: {detail}"],
        verifier_version=VERSION,
        checked_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )


def load_and_verify(
    path: str,
    cli_pubkey: str,
    *,
    witness: list[JsonObject] | None = None,
    bank_statement: JsonObject | None = None,
    run_twin: bool = False,
    strict_warnings: bool = False,
    witness_pubkey: str | None = None,
    current_head: str | None = None,
    fresh_from_witness: bool = False,
    max_lag: int = 0,
) -> VerificationReport:
    try:
        bundle = Bundle.load(Path(path))
    except BundleError as exc:
        return _unreadable("unknown", exc.code, exc.detail)
    return verify_bundle(
        bundle,
        cli_pubkey,
        witness=witness,
        bank_statement=bank_statement,
        run_twin=run_twin,
        strict_warnings=strict_warnings,
        witness_pubkey=witness_pubkey,
        current_head=current_head,
        fresh_from_witness=fresh_from_witness,
        max_lag=max_lag,
    )
