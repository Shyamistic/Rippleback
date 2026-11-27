"""Dev fault families F01, F05, F06 and F13 for W11.

Fault authorship stays in this package.  The monitor must not import it or read its payloads;
held-out families are kept outside this repository.
"""

from .injector import FaultInjectionError, FaultScenario, inject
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

__all__ = [
    "DEFAULT_CARRIERS",
    "FAMILY_TITLES",
    "HIDING_TECHNIQUES",
    "SUPPORTED_FAMILIES",
    "FaultInjectionError",
    "FaultScenario",
    "FaultSpec",
    "FaultSpecError",
    "InvoicePayload",
    "all_hiding_techniques",
    "hidden_invoice_payload",
    "inject",
]
