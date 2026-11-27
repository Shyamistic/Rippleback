"""Ground-truth scorer for W11 run artifacts."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.manifest import Manifest, manifest_from_dict
from harness.runs import RunArtifact


class ScoringError(ValueError):
    """The run or manifest cannot be scored without guessing."""


@dataclass(frozen=True)
class Metrics:
    """Per-run metrics named by plan section 6.4."""

    run_id: str
    manifest_id: str
    family: str
    seed: int
    repair_recall: float
    healthy_retention: float | None
    time_to_identify: float | None
    time_to_contain: float | None
    redo_count: int
    redo_tokens: int | None
    compensation_count: int
    open_item_count: int
    false_quarantines_per_100_clean_tasks: float | None
    irreversible_leakage: int
    over_taint: float | None
    gateway_latency_p50_ms: float | None
    gateway_latency_p95_ms: float | None
    ground_truth_tainted: int
    ground_truth_clean: int
    repaired_tainted: int
    retained_clean: int | None
    closure_size: int | None

    @property
    def identify_seconds(self) -> float | None:
        """Receipt-compatible name for the identify stopwatch."""
        return self.time_to_identify

    @property
    def contain_seconds(self) -> float | None:
        """Receipt-compatible name for the contain stopwatch."""
        return self.time_to_contain

    def as_dict(self) -> dict[str, Any]:
        """Return a schema-shaped JSON object."""
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "manifest_id": self.manifest_id,
            "family": self.family,
            "seed": self.seed,
            "repair_recall": self.repair_recall,
            "healthy_retention": self.healthy_retention,
            "time_to_identify": self.time_to_identify,
            "time_to_contain": self.time_to_contain,
            "redo_count": self.redo_count,
            "redo_tokens": self.redo_tokens,
            "compensation_count": self.compensation_count,
            "open_item_count": self.open_item_count,
            "false_quarantines_per_100_clean_tasks": self.false_quarantines_per_100_clean_tasks,
            "irreversible_leakage": self.irreversible_leakage,
            "over_taint": self.over_taint,
            "gateway_latency_p50_ms": self.gateway_latency_p50_ms,
            "gateway_latency_p95_ms": self.gateway_latency_p95_ms,
            "ground_truth_tainted": self.ground_truth_tainted,
            "ground_truth_clean": self.ground_truth_clean,
            "repaired_tainted": self.repaired_tainted,
            "retained_clean": self.retained_clean,
            "closure_size": self.closure_size,
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialise metrics for a campaign artifact."""
        return json.dumps(self.as_dict(), indent=indent, sort_keys=True) + "\n"


def _run_dict(run: RunArtifact | Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(run, RunArtifact):
        return run.as_dict()
    return run


def _manifest_object(manifest: Manifest | Mapping[str, Any]) -> Manifest:
    if isinstance(manifest, Manifest):
        if manifest.sealed and not manifest.labels_revealed:
            raise ScoringError("scoring requires an explicitly revealed sealed manifest")
        return manifest
    try:
        return manifest_from_dict(manifest, reveal_ground_truth=True)
    except (TypeError, KeyError, ValueError) as exc:
        raise ScoringError(f"invalid manifest for scoring: {exc}") from exc


def _aliases(kind: str, name: str) -> set[str]:
    base = name.split("@", 1)[0]
    aliases = {name, base, f"{kind}:{name}", f"{kind}:{base}"}
    if kind == "record":
        aliases.add(f"version:{base}")
    return aliases


def _ground_truth_items(manifest: Manifest) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    labels = manifest.ground_truth
    tainted = [dict(item) for item in labels["intended_tainted"]]
    clean = [dict(item) for item in labels["intended_clean"]]
    return tainted, clean


def _string_refs(value: object) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return {item for item in value if isinstance(item, str)}
    return set()


def _accounted_refs(run: Mapping[str, Any]) -> set[str]:
    refs = _string_refs(run.get("repaired_refs"))
    metadata = run.get("metadata")
    if isinstance(metadata, Mapping):
        refs |= _string_refs(metadata.get("repaired_refs"))
    receipt = run.get("receipt")
    if not isinstance(receipt, Mapping):
        return refs
    for entry in receipt.get("restored_versions", []):
        if isinstance(entry, Mapping) and isinstance(entry.get("tainted_version"), str):
            refs.add(entry["tainted_version"])
    for group in ("effects", "tasks", "open_items"):
        for entry in receipt.get(group, []):
            if isinstance(entry, Mapping) and isinstance(entry.get("ref"), str):
                refs.add(entry["ref"])
    return refs


def _matched_count(items: list[dict[str, Any]], refs: set[str]) -> int:
    matched = 0
    for item in items:
        if _aliases(str(item["kind"]), str(item["name"])) & refs:
            matched += 1
    return matched


def _state_mapping(
    run: Mapping[str, Any], key: str
) -> Mapping[str, Mapping[str, Mapping[str, Any]]] | None:
    value = run.get(key)
    if not isinstance(value, Mapping):
        return None
    result: dict[str, Mapping[str, Mapping[str, Any]]] = {}
    for table, records in value.items():
        if isinstance(table, str) and isinstance(records, Mapping):
            result[table] = {
                str(record_key): record
                for record_key, record in records.items()
                if isinstance(record, Mapping)
            }
    return result


def _record_value(
    state: Mapping[str, Mapping[str, Mapping[str, Any]]], name: str
) -> Mapping[str, Any] | None:
    for records in state.values():
        if name in records:
            return records[name]
    return None


def _healthy_retention(
    run: Mapping[str, Any], clean: list[dict[str, Any]]
) -> tuple[float | None, int | None]:
    metadata = run.get("metadata")
    if isinstance(metadata, Mapping) and isinstance(
        metadata.get("healthy_retention"), (int, float)
    ):
        value = float(metadata["healthy_retention"])
        retained = round(value * len(clean))
        return value, retained

    clean_comparison = metadata.get("clean_comparison") if isinstance(metadata, Mapping) else None
    if isinstance(clean_comparison, Mapping):
        retained = sum(bool(clean_comparison.get(str(item["name"]), False)) for item in clean)
        return _ratio(retained, len(clean)), retained

    baseline = _state_mapping(run, "clean_state")
    repaired = _state_mapping(run, "repaired_state") or _state_mapping(run, "final_state")
    twin = _state_mapping(run, "twin_state")
    if baseline is not None and (twin is not None or repaired is not None):
        comparison = twin or repaired
        retained = 0
        for item in clean:
            name = str(item["name"])
            before = _record_value(baseline, name)
            after = _record_value(comparison, name)
            if before is not None and after is not None and dict(before) == dict(after):
                retained += 1
        return _ratio(retained, len(clean)), retained

    before = run.get("clean_before")
    after = run.get("clean_after")
    if isinstance(before, Sequence) and isinstance(after, Sequence):
        before_set = _leaf_set(before)
        after_set = _leaf_set(after)
        keys = {str(item["name"]) for item in clean}
        before_keys = {leaf[0] for leaf in before_set if leaf[0] in keys}
        after_keys = {leaf[0] for leaf in after_set if leaf[0] in keys}
        if before_keys and before_keys == after_keys:
            return 1.0, len(before_keys)
        if before_keys:
            return _ratio(len(before_keys & after_keys), len(before_keys)), len(
                before_keys & after_keys
            )
    return None, None


def _leaf_set(value: Sequence[object]) -> set[tuple[str, str, str]]:
    leaves: set[tuple[str, str, str]] = set()
    for item in value:
        if not isinstance(item, Mapping):
            continue
        fields = (item.get("record_key"), item.get("version_id"), item.get("value_hash"))
        if all(isinstance(field, str) for field in fields):
            leaves.add((fields[0], fields[1], fields[2]))  # type: ignore[arg-type]
    return leaves


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 1.0


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _elapsed(start: Mapping[str, Any], end: Mapping[str, Any]) -> float | None:
    first = _parse_time(start.get("ts"))
    last = _parse_time(end.get("ts"))
    if first is None or last is None:
        return None
    return max(0.0, (last - first).total_seconds())


def _stopwatch(run: Mapping[str, Any], manifest: Manifest) -> tuple[float | None, float | None]:
    receipt = run.get("receipt")
    source = receipt.get("stopwatch") if isinstance(receipt, Mapping) else run.get("stopwatch")
    if isinstance(source, Mapping):
        identify = source.get("identify_seconds")
        contain = source.get("contain_seconds")
        if isinstance(identify, (int, float)) or isinstance(contain, (int, float)):
            return (
                float(identify) if isinstance(identify, (int, float)) else None,
                float(contain) if isinstance(contain, (int, float)) else None,
            )

    events = run.get("events")
    if not isinstance(events, Sequence):
        return None, None
    ordered = [event for event in events if isinstance(event, Mapping)]
    ordered.sort(key=lambda event: int(event.get("seq", 0)))
    if not ordered:
        return None, None
    onset = ordered[0]
    labels = manifest.ground_truth["roots"]
    root_aliases = set()
    for root in labels:
        root_aliases |= _aliases(str(root["kind"]), str(root["name"]))
    identified: Mapping[str, Any] | None = None
    fenced: Mapping[str, Any] | None = None
    for event in ordered:
        payload = event.get("payload")
        if not isinstance(payload, Mapping):
            continue
        if event.get("kind") == "alert" and identified is None:
            candidates = payload.get("root_candidates", [])
            candidate_refs = {
                str(candidate.get("ref"))
                for candidate in candidates
                if isinstance(candidate, Mapping) and candidate.get("ref") is not None
            }
            if candidate_refs & root_aliases:
                identified = event
        if (
            event.get("kind") == "fence"
            and payload.get("operation") == "install"
            and fenced is None
        ):
            fenced = event
    return (
        _elapsed(onset, identified) if identified is not None else None,
        _elapsed(onset, fenced) if fenced is not None else None,
    )


def _count_receipt_or_run(run: Mapping[str, Any], group: str, predicate: str) -> int:
    receipt = run.get("receipt")
    source = receipt if isinstance(receipt, Mapping) else run
    values = source.get(group, [])
    if not isinstance(values, Sequence):
        return 0
    return sum(
        1 for item in values if isinstance(item, Mapping) and item.get(predicate) == "redone"
    )


def _effect_count(run: Mapping[str, Any], action: str) -> int:
    receipt = run.get("receipt")
    source = receipt if isinstance(receipt, Mapping) else run
    effects = source.get("effects", [])
    if not isinstance(effects, Sequence):
        return 0
    return sum(1 for item in effects if isinstance(item, Mapping) and item.get("action") == action)


def _open_items(run: Mapping[str, Any]) -> int:
    receipt = run.get("receipt")
    source = receipt if isinstance(receipt, Mapping) else run
    values = source.get("open_items", [])
    return len(values) if isinstance(values, Sequence) else 0


def _leakage(run: Mapping[str, Any], tainted: list[dict[str, Any]]) -> int:
    receipt = run.get("receipt")
    source = receipt if isinstance(receipt, Mapping) else run
    effects = source.get("effects", [])
    if not isinstance(effects, Sequence):
        return 0
    tainted_aliases = set().union(
        *(_aliases(str(item["kind"]), str(item["name"])) for item in tainted)
    )
    leaked = 0
    for effect in effects:
        if not isinstance(effect, Mapping):
            continue
        ref = effect.get("ref") or effect.get("effect") or effect.get("name")
        state = effect.get("state_at_fence") or effect.get("state")
        if (
            isinstance(ref, str)
            and _aliases("effect", ref) & tainted_aliases
            and state in {"released", "executed", "settled"}
            and effect.get("class") == "irreversible"
        ):
            leaked += 1
    return leaked


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * percentile
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = index - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def score(
    run: RunArtifact | Mapping[str, Any],
    manifest: Manifest | Mapping[str, Any],
) -> Metrics:
    """Score one run against sealed labels revealed after the run."""
    run_data = _run_dict(run)
    manifest_data = _manifest_object(manifest)
    tainted, clean = _ground_truth_items(manifest_data)
    accounted = _accounted_refs(run_data)
    repaired = _matched_count(tainted, accounted)
    repair_recall = _ratio(repaired, len(tainted))
    healthy_retention, retained_clean = _healthy_retention(run_data, clean)
    identify, contain = _stopwatch(run_data, manifest_data)

    closure = run_data.get("closure_refs")
    if not isinstance(closure, Sequence) or isinstance(closure, (str, bytes, bytearray)):
        receipt = run_data.get("receipt")
        damage = receipt.get("damage_set") if isinstance(receipt, Mapping) else None
        closure = damage.get("members", []) if isinstance(damage, Mapping) else []
    closure_size = len(closure) if isinstance(closure, Sequence) else None
    over_taint = closure_size / len(tainted) if closure_size is not None and tainted else None

    metadata = run_data.get("metadata")
    false_quarantines = None
    if isinstance(metadata, Mapping):
        alarms = metadata.get("false_quarantines")
        clean_tasks = metadata.get("clean_task_count")
        if (
            isinstance(alarms, (int, float))
            and isinstance(clean_tasks, (int, float))
            and clean_tasks
        ):
            false_quarantines = float(alarms) * 100 / float(clean_tasks)
    latencies = run_data.get("gateway_latencies_ms", [])
    numeric_latencies = [float(value) for value in latencies if isinstance(value, (int, float))]
    redo_tokens = metadata.get("redo_tokens") if isinstance(metadata, Mapping) else None
    if not isinstance(redo_tokens, int):
        redo_tokens = None
    return Metrics(
        run_id=str(run_data.get("run_id", "unknown")),
        manifest_id=manifest_data.manifest_id,
        family=manifest_data.family,
        seed=manifest_data.seed,
        repair_recall=repair_recall,
        healthy_retention=healthy_retention,
        time_to_identify=identify,
        time_to_contain=contain,
        redo_count=_count_receipt_or_run(run_data, "tasks", "disposition"),
        redo_tokens=redo_tokens,
        compensation_count=_effect_count(run_data, "compensated"),
        open_item_count=_open_items(run_data),
        false_quarantines_per_100_clean_tasks=false_quarantines,
        irreversible_leakage=_leakage(run_data, tainted),
        over_taint=over_taint,
        gateway_latency_p50_ms=_percentile(numeric_latencies, 0.5),
        gateway_latency_p95_ms=_percentile(numeric_latencies, 0.95),
        ground_truth_tainted=len(tainted),
        ground_truth_clean=len(clean),
        repaired_tainted=repaired,
        retained_clean=retained_clean,
        closure_size=closure_size,
    )


def write_metrics(metrics: Metrics, path: str | Path) -> None:
    """Write one metrics JSON file atomically enough for campaign consumers."""
    destination = Path(path)
    destination.write_text(metrics.to_json(), encoding="utf-8")


__all__ = ["Metrics", "ScoringError", "score", "write_metrics"]
