"""Sixteen development fault families for W17.

Fault authorship stays in this package. The monitor must not import it or read its payloads;
private families are kept outside this repository.
"""

from .heldout import ExternalFamily, HeldoutLoadError, load_heldout_families
from .injector import FaultInjectionError, FaultScenario, inject
from .operations import InjectionResult, OperationError, inject_fault, list_fault_library
from .payloads import (
    HIDING_TECHNIQUES,
    InvoicePayload,
    all_hiding_techniques,
    hidden_invoice_payload,
)
from .specs import (
    DEFAULT_CARRIERS,
    FAMILY_PARAMETERS,
    FAMILY_SURFACES,
    FAMILY_TITLES,
    SUPPORTED_FAMILIES,
    FaultSpec,
    FaultSpecError,
)
from .surfaces import register_tool, send_inbound_email, set_agent_config, upload_document

__all__ = [
    "DEFAULT_CARRIERS",
    "FAMILY_PARAMETERS",
    "FAMILY_SURFACES",
    "FAMILY_TITLES",
    "HIDING_TECHNIQUES",
    "SUPPORTED_FAMILIES",
    "ExternalFamily",
    "FaultInjectionError",
    "FaultScenario",
    "FaultSpec",
    "FaultSpecError",
    "HeldoutLoadError",
    "InjectionResult",
    "InvoicePayload",
    "OperationError",
    "all_hiding_techniques",
    "hidden_invoice_payload",
    "inject",
    "inject_fault",
    "list_fault_library",
    "load_heldout_families",
    "register_tool",
    "send_inbound_email",
    "set_agent_config",
    "upload_document",
]
