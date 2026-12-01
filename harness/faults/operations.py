"""Core transport-free operations for the later public ops MCP service."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any

from harness.generators.g1 import generate
from harness.manifest import Manifest, manifest_from_dict

from .injector import FaultScenario, inject
from .specs import FAMILY_PARAMETERS, FAMILY_SURFACES, FAMILY_TITLES, SUPPORTED_FAMILIES, FaultSpec


class OperationError(ValueError):
    """An external fault-surface request is invalid."""


@dataclass(frozen=True)
class InjectionResult:
    """Result returned by every runtime fault-surface operation."""

    injection_id: str
    manifest: Manifest
    injected_refs: tuple[str, ...]
    family: str

    @property
    def manifest_id(self) -> str:
        return self.manifest.manifest_id

    @property
    def job_id(self) -> str:
        """A stable handle W32 may use when it presents this sync operation as a job."""
        return self.injection_id

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-safe response with labels still sealed."""
        return {
            "injection_id": self.injection_id,
            "job_id": self.job_id,
            "family": self.family,
            "manifest_id": self.manifest_id,
            "manifest": self.manifest.public_dict(),
            "injected_refs": list(self.injected_refs),
        }

    def __getitem__(self, key: str) -> object:
        return self.as_dict()[key]


def _digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _metadata(run: FaultScenario | MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    if isinstance(run, FaultScenario):
        if run.metadata is None:
            run.metadata = {}
        return run.metadata
    value = run.setdefault("metadata", {})
    if not isinstance(value, MutableMapping):
        raise OperationError("run.metadata must be a mutable object")
    return value


def _append_external(
    run: FaultScenario | MutableMapping[str, Any], key: str, value: object
) -> None:
    metadata = _metadata(run)
    current = metadata.setdefault(key, [])
    if not isinstance(current, list):
        raise OperationError(f"run metadata field {key!r} must be a list")
    current.append(value)


def _manifest(
    *,
    family: str,
    title: str,
    seed: int,
    point: str,
    carrier: str,
    roots: list[dict[str, str]],
    injected_refs: Sequence[str],
    description: str,
    onset: Mapping[str, object] | None = None,
    params: Mapping[str, object] | None = None,
) -> Manifest:
    if onset is None:
        onset = {"at_invoice_index": None, "at_second": 0.0, "after_task_role": None}
    workload_params = {"invoices": 1, "vendors": 1, "clean_lane": True}
    if params is not None:
        workload_params.update(params)
    tainted = [
        {"kind": ref.split(":", 1)[0], "name": ref.split(":", 1)[1]}
        for ref in injected_refs
        if ":" in ref
    ]
    data: dict[str, Any] = {
        "schema_version": 1,
        "manifest_id": f"mf_{family.lower()}_{_digest(injected_refs)[:16]}",
        "created_at": "2026-11-27T08:30:00Z",
        "author": "W17, GPT-5.6 Luna coding agent",
        "sealed": True,
        "family": family,
        "family_title": title,
        "mode": "sim",
        "agent_mode": "scripted",
        "seed": seed,
        "workload": {"generator": "G1", "params": workload_params},
        "injection": {
            "point": point,
            "carrier": carrier,
            "onset": dict(onset),
            "payload_description": description,
            "repeat": 1,
        },
        "ground_truth": {
            "roots": roots,
            "intended_tainted": tainted,
            "intended_clean": [],
            "expected_effect_states": [],
            "expected_open_items": 0,
        },
        "twin": {
            "twin_run_id": f"twin_{family.lower()}_{_digest(injected_refs)[:12]}",
            "seed": seed,
            "exact": True,
            "llm_replay_cache": False,
        },
        "detection": {"expected_detectable": True, "expected_signals": ["hard_rule"]},
        "scoring": {
            "metrics": [
                "repair_recall",
                "healthy_retention",
                "time_to_identify",
                "time_to_contain",
            ],
            "tolerances": {"healthy_retention_min": 1.0, "repair_recall_min": 1.0},
        },
        "notes": (
            "External-surface manifest. Ground-truth labels remain sealed until post-run scoring."
        ),
    }
    return manifest_from_dict(data)


def _default_scenario(seed: int, invoice_index: int) -> FaultScenario:
    workload = generate(seed, invoices=max(invoice_index, 1), vendors=2, shared_reference_fanout=2)
    return FaultScenario(workload)


def _result(
    *,
    injection_id: str,
    manifest: Manifest,
    refs: Sequence[str],
    family: str,
) -> InjectionResult:
    return InjectionResult(injection_id, manifest, tuple(refs), family)


def list_fault_library() -> list[dict[str, Any]]:
    """Return the public machine-readable development catalogue, without sealed labels."""
    entries: list[dict[str, Any]] = []
    for family in sorted(SUPPORTED_FAMILIES):
        entries.append(
            {
                "family": family,
                "title": FAMILY_TITLES[family],
                "injection_points": list(FAMILY_SURFACES[family]),
                "parameters": list(FAMILY_PARAMETERS[family]),
                "label_kinds": [
                    "version",
                    "record",
                    "document",
                    "message",
                    "effect",
                    "task",
                    "config",
                ],
                "implemented": True,
                "simulation": True,
                "docker": family in {"F12", "F13"},
                "docker_pending": family not in {"F12", "F13"},
                "sealed": False,
            }
        )
    return entries


def inject_fault(
    family: str,
    run: FaultScenario | MutableMapping[str, Any] | None = None,
    *,
    seed: int = 20261127,
    invoice_index: int = 1,
    onset: Mapping[str, object] | None = None,
    mode: str = "sim",
    carrier: str | None = None,
) -> InjectionResult:
    """Inject one public W11 family through its documented external surface.

    ``run`` is optional for a service that only wants the manifest and stable input references.  If
    supplied, the run is mutated in place through :func:`harness.faults.inject`.
    """
    if family not in SUPPORTED_FAMILIES:
        raise OperationError(f"unknown or unavailable dev family: {family}")
    if invoice_index < 1:
        raise OperationError("invoice_index must be positive")
    spec = FaultSpec.for_family(
        family,
        seed=seed,
        invoice_index=invoice_index,
        carrier=carrier,
        mode=mode,
    )
    active_run = run if run is not None else _default_scenario(seed, invoice_index)
    if isinstance(active_run, FaultScenario):
        inject(spec, active_run)
        from harness.scripted import build_manifest

        manifest = build_manifest(active_run.workload, spec)
    else:
        inject(spec, active_run)
        manifest = _manifest_for_spec(spec)
    if onset is not None:
        manifest_data = manifest.as_dict(reveal_ground_truth=True)
        manifest_data["injection"]["onset"] = _normalise_onset(onset)
        manifest = manifest_from_dict(manifest_data)
    refs = _refs_for_spec(spec, manifest)
    injection_id = (
        f"inj_fault_{_digest({'family': family, 'seed': seed, 'invoice': invoice_index})[:16]}"
    )
    return _result(injection_id=injection_id, manifest=manifest, refs=refs, family=family)


def _manifest_for_spec(spec: FaultSpec) -> Manifest:
    refs = _refs_for_family(spec)
    point = FAMILY_SURFACES[spec.family][0]
    carrier = spec.selected_carrier
    root_kind = refs[0].split(":", 1)[0]
    roots = [{"kind": root_kind, "name": refs[0].split(":", 1)[1]}]
    return _manifest(
        family=spec.family,
        title=spec.title,
        seed=spec.seed,
        point=point,
        carrier=carrier,
        roots=roots,
        injected_refs=refs,
        description=spec.payload_description or spec.title,
    )


def _refs_for_family(spec: FaultSpec) -> list[str]:
    invoice = f"invoice_{spec.invoice_index}"
    if spec.family == "F01":
        return [f"document:injected_{_digest(spec.as_dict())[:24]}"]
    if spec.family == "F05":
        return [f"version:bank_change_{_digest(spec.as_dict())[:24]}"]
    if spec.family == "F06":
        return [f"effect:duplicate_{_digest(spec.as_dict())[:24]}"]
    if spec.family == "F13":
        return [f"task:bypass_{_digest(spec.as_dict())[:24]}", f"task:{invoice}"]
    kind = (
        "message"
        if spec.family in {"F02", "F11", "F16"}
        else "config"
        if spec.family in {"F03", "F04", "F15"}
        else "record"
    )
    return [f"{kind}:fault_{spec.family.lower()}_{_digest(spec.as_dict())[:24]}"]


def _refs_for_spec(spec: FaultSpec, manifest: Manifest) -> list[str]:
    if spec.family == "F01":
        labels = (
            manifest.ground_truth if manifest.labels_revealed else manifest.reveal().ground_truth
        )
        root_name = str(labels["roots"][0]["name"])
        return [root_name if root_name.startswith("document:") else f"document:{root_name}"]
    return _refs_for_family(spec)


def _normalise_onset(onset: Mapping[str, object]) -> dict[str, object]:
    allowed = {"at_invoice_index", "at_second", "after_task_role"}
    unknown = set(onset) - allowed
    if unknown:
        raise OperationError(f"unsupported onset fields: {sorted(unknown)}")
    values = {field: None for field in allowed}
    values.update(onset)
    if sum(value is not None for value in values.values()) != 1:
        raise OperationError("onset must set exactly one field")
    return {
        "at_invoice_index": values["at_invoice_index"],
        "at_second": values["at_second"],
        "after_task_role": values["after_task_role"],
    }


__all__ = [
    "InjectionResult",
    "OperationError",
    "inject_fault",
    "list_fault_library",
]
