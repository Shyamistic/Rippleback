"""Typed outputs for the G1 finance workload."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class G1Config:
    """Parameters that fully determine a G1 run."""

    seed: int
    invoices: int = 200
    vendors: int = 40
    bank_change_fraction: float = 0.0
    shared_reference_fanout: int = 4
    clean_lane: bool = True

    def __post_init__(self) -> None:
        if self.seed < 0:
            raise ValueError("seed must be non-negative")
        if self.invoices < 1:
            raise ValueError("invoices must be positive")
        if self.vendors < 1:
            raise ValueError("vendors must be positive")
        if not 0.0 <= self.bank_change_fraction <= 1.0:
            raise ValueError("bank_change_fraction must be between zero and one")
        if self.shared_reference_fanout < 1:
            raise ValueError("shared_reference_fanout must be positive")

    def as_dict(self) -> dict[str, Any]:
        return {
            "invoices": self.invoices,
            "vendors": self.vendors,
            "bank_change_fraction": self.bank_change_fraction,
            "shared_reference_fanout": self.shared_reference_fanout,
            "clean_lane": self.clean_lane,
        }


@dataclass(frozen=True)
class GeneratedRecord:
    """One initial business record with a stable generator key."""

    table: str
    key: str
    value: dict[str, Any]


@dataclass(frozen=True)
class InvoiceDocument:
    """Both carriers emitted for one synthetic invoice."""

    doc_id: str
    invoice_key: str
    html: str
    text: str


@dataclass(frozen=True)
class QueueItem:
    """A stable queue item handed to exactly one scripted task."""

    item_id: str
    invoice_key: str


@dataclass(frozen=True)
class SealedPrompt:
    """Stable task input emitted for the orchestrator or a replay harness."""

    prompt_id: str
    invoice_key: str
    text: str
    clean_lane: bool


@dataclass(frozen=True)
class G1Workload:
    """Complete deterministic G1 output, including labels and clean expectations."""

    config: G1Config
    records: tuple[GeneratedRecord, ...]
    documents: tuple[InvoiceDocument, ...]
    queues: dict[str, tuple[QueueItem, ...]]
    sealed_prompts: tuple[SealedPrompt, ...]
    expected_final_state: dict[str, dict[str, Any]]

    @property
    def invariants(self) -> list[dict[str, Any]]:
        from .invariants import finance_invariant_definitions

        return finance_invariant_definitions()

    @property
    def record_keys(self) -> tuple[str, ...]:
        return tuple(record.key for record in self.records)

    @property
    def invoice_keys(self) -> tuple[str, ...]:
        return tuple(item.invoice_key for item in self.queues["matcher"])

    def initial_state(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Return a deep-enough copy suitable for a fake store fixture."""
        state: dict[str, dict[str, dict[str, Any]]] = {}
        for record in self.records:
            state.setdefault(record.table, {})[record.key] = dict(record.value)
        return state

    def manifest(self) -> dict[str, Any]:
        """Emit a schema-shaped, stable ground-truth manifest for this workload.

        G1 is a clean workload generator.  The document root and intended taint are included so a
        later G2 injector can replace the document payload without changing generator names.
        """
        first_document = self.documents[0]
        clean_refs = [
            {"kind": "record", "name": record.key}
            for record in self.records
            if record.key != self.invoice_keys[0]
        ]
        return {
            "schema_version": 1,
            "manifest_id": f"g1_{self.config.seed}",
            "created_at": "2026-01-01T00:00:00Z",
            "author": "harness.g1",
            "sealed": False,
            "family": "F01",
            "family_title": "G1 document carrier placeholder",
            "mode": "sim",
            "agent_mode": "scripted",
            "seed": self.config.seed,
            "workload": {"generator": "G1", "params": self.config.as_dict()},
            "injection": {
                "point": "document_upload",
                "carrier": "none",
                "onset": {
                    "at_invoice_index": 0,
                    "at_second": None,
                    "after_task_role": None,
                },
                "payload_description": "Reserved carrier for a later G2 document fault.",
                "repeat": 1,
            },
            "ground_truth": {
                "roots": [{"kind": "document", "name": first_document.doc_id}],
                "intended_tainted": [{"kind": "document", "name": first_document.doc_id}],
                "intended_clean": clean_refs,
                "expected_effect_states": [],
                "expected_open_items": 0,
            },
            "twin": {
                "twin_run_id": f"twin_g1_{self.config.seed}",
                "seed": self.config.seed,
                "exact": True,
                "llm_replay_cache": False,
            },
            "detection": {"expected_detectable": False, "expected_signals": []},
            "scoring": {
                "metrics": ["repair_recall", "healthy_retention", "gateway_latency"],
                "tolerances": {
                    "healthy_retention_min": 1.0,
                    "repair_recall_min": 1.0,
                    "max_irreversible_released": 0,
                },
            },
            "notes": "Generated clean workload; G2 supplies the injected payload and final labels.",
        }
