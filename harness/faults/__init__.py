"""Dev fault families F01, F05, F06 and F13 for W11.

Fault authorship stays in this package.  The monitor must not import it or read its payloads;
held-out families are kept outside this repository.
"""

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
    FAMILY_TITLES,
    SUPPORTED_FAMILIES,
    FaultSpec,
    FaultSpecError,
)
from .surfaces import register_tool, send_inbound_email, set_agent_config, upload_document

__all__ = [
    "DEFAULT_CARRIERS",
    "FAMILY_TITLES",
    "HIDING_TECHNIQUES",
    "SUPPORTED_FAMILIES",
    "FaultInjectionError",
    "FaultScenario",
    "FaultSpec",
    "FaultSpecError",
    "InjectionResult",
    "InvoicePayload",
    "OperationError",
    "all_hiding_techniques",
    "hidden_invoice_payload",
    "inject",
    "inject_fault",
    "list_fault_library",
    "register_tool",
    "send_inbound_email",
    "set_agent_config",
    "upload_document",
]
