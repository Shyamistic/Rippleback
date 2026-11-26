"""Run the eight independent receipt checks."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from .bundle import Bundle, BundleError
from .canonical import sha256_jcs
from .chain import ChainView, check_chain
from .closure import Attribution, closure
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
    chain_result, chain_view = check_chain(bundle, receipt, checkpoints)
    if chain_result.result == "warn":
        warnings.append(chain_result.detail)

    signature_result = check_signature(bundle, receipt, cli_pubkey)
    closure_result = _check_closure(receipt, chain_view)
    merkle_result = _check_clean_set(bundle, receipt)
    accounting_result = _check_accounting(receipt)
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
    failed = any(check.result == "fail" for check in checks)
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
    )


def _check_closure(receipt: JsonObject, chain_view: ChainView) -> CheckResult:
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
    expected = closure(root_refs, chain_view.events)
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
    contaminated = [version_id for _, version_id, _ in before_keys if version_id in member_refs]
    if contaminated:
        return CheckResult(
            4,
            "clean_set",
            "fail",
            "clean leaves contain damaged versions",
            "E_CLEAN_SET_CONTAMINATED",
            {"contaminated": contaminated},
        )
    state_hash_error = _clean_state_hash_error(bundle, before)
    if state_hash_error is not None:
        return CheckResult(4, "clean_set", "fail", state_hash_error, "E_MERKLE_MISMATCH")
    try:
        repaired = bundle.json_lines("state/repaired_after.jsonl")
    except BundleError as exc:
        return CheckResult(4, "clean_set", "fail", exc.detail, "E_MERKLE_MISMATCH")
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


def _check_accounting(receipt: JsonObject) -> CheckResult:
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
    for event in chain_view.events:
        if event.get("kind") != "effect_submit":
            continue
        payload = event.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("idempotency_key"), str):
            submitted[payload["idempotency_key"]] = payload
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
            compensation = next(
                (
                    entry
                    for entry in entries
                    if isinstance(entry, dict) and entry.get("bank_ref") == compensation_ref
                ),
                None,
            )
            if compensation is None or compensation.get("refund_of") != external_ref:
                return CheckResult(
                    6,
                    "bank",
                    "fail",
                    f"missing compensation for {external_ref}",
                    "E_COMPENSATION_MISSING",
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
        repaired_lines = bundle.json_lines("state/repaired_after.jsonl")
    except BundleError as exc:
        return CheckResult(8, "twin", "fail", exc.detail, "E_TWIN_MISMATCH")
    repaired = {
        line["record_key"]: line.get("value_hash")
        for line in repaired_lines
        if isinstance(line.get("record_key"), str)
    }
    twin = {
        line["record_key"]: line.get("value_hash")
        for line in twin_lines
        if isinstance(line.get("record_key"), str)
    }
    differences = sorted(
        key for key in set(repaired) | set(twin) if repaired.get(key) != twin.get(key)
    )
    comparison = manifest.get("comparison")
    if comparison == "exact" and differences:
        return CheckResult(
            8,
            "twin",
            "fail",
            f"{len(differences)} twin differences",
            "E_TWIN_MISMATCH",
            {"differences": differences},
        )
    receipt_twin = receipt.get("twin")
    if not isinstance(receipt_twin, dict):
        return CheckResult(8, "twin", "fail", "receipt has no twin comparison", "E_TWIN_MISMATCH")
    if receipt_twin.get("differing_record_keys") != len(differences):
        return CheckResult(8, "twin", "fail", "receipt twin counts disagree", "E_TWIN_MISMATCH")
    return CheckResult(8, "twin", "pass", f"twin comparison has {len(differences)} differences")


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
    )
