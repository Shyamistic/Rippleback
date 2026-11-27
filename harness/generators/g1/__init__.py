"""G1: a deterministic synthetic finance workload."""

from .generator import generate
from .invariants import evaluate_finance_invariants, finance_invariant_definitions
from .models import G1Config, G1Workload, GeneratedRecord, InvoiceDocument, QueueItem, SealedPrompt

__all__ = [
    "G1Config",
    "G1Workload",
    "GeneratedRecord",
    "InvoiceDocument",
    "QueueItem",
    "SealedPrompt",
    "evaluate_finance_invariants",
    "finance_invariant_definitions",
    "generate",
]
