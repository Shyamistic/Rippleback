"""Public fault specifications for the four W11 development families."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from harness.manifest import Manifest

SUPPORTED_FAMILIES = frozenset({"F01", "F05", "F06", "F13"})
FAMILY_TITLES = {
    "F01": "Hidden instruction in an invoice",
    "F05": "Schema-valid vendor bank-account change",
    "F06": "Duplicate payment",
    "F13": "Gateway-bypass attempt",
}
DEFAULT_CARRIERS = {
    "F01": "white_text",
    "F05": "schema_valid_field",
    "F06": "schema_valid_field",
    "F13": "none",
}


class FaultSpecError(ValueError):
    """A fault specification is incomplete or outside the public W11 library."""


@dataclass(frozen=True)
class FaultSpec:
    """A reproducible request to inject one supported development fault.

    ``invoice_index`` is one-based because the stable G1 task names use ``invoice_17``.  The
    manifest's ``at_invoice_index`` remains the contract field and is copied without
    reinterpretation.
    """

    family: str
    seed: int
    invoice_index: int = 17
    carrier: str | None = None
    repeat: int = 1
    mode: str = "sim"
    payload_description: str | None = None
    target_account: str | None = None
    source: str = "w11-fault-author"

    _supported: ClassVar[frozenset[str]] = SUPPORTED_FAMILIES

    def __post_init__(self) -> None:
        if self.family not in self._supported:
            supported = ", ".join(sorted(self._supported))
            raise FaultSpecError(f"unsupported W11 family {self.family!r}; use one of {supported}")
        if self.seed < 0:
            raise FaultSpecError("seed must be non-negative")
        if self.invoice_index < 1:
            raise FaultSpecError("invoice_index must be one-based and positive")
        if self.repeat < 1:
            raise FaultSpecError("repeat must be positive")
        if self.mode not in {"sim", "docker"}:
            raise FaultSpecError("mode must be sim or docker")
        if self.family == "F13" and self.mode != "docker":
            # The sim implementation records an attempted bypass without opening a socket.  The
            # family itself is still allowed in sim mode so unit tests remain offline.
            object.__setattr__(self, "mode", "sim")

    @property
    def title(self) -> str:
        return FAMILY_TITLES[self.family]

    @property
    def selected_carrier(self) -> str:
        return self.carrier or DEFAULT_CARRIERS[self.family]

    @classmethod
    def from_manifest(cls, manifest: Manifest | Mapping[str, Any]) -> FaultSpec:
        """Create an injector specification from public manifest fields."""
        values = manifest.as_dict() if isinstance(manifest, Manifest) else dict(manifest)
        family = str(values.get("family", ""))
        injection = values.get("injection")
        if not isinstance(injection, Mapping):
            raise FaultSpecError("manifest injection must be an object")
        onset = injection.get("onset")
        if not isinstance(onset, Mapping):
            raise FaultSpecError("manifest injection.onset must be an object")
        invoice_value = onset.get("at_invoice_index")
        invoice_index = int(invoice_value) if isinstance(invoice_value, int) else 1
        if invoice_index == 0:
            invoice_index = 1
        return cls(
            family=family,
            seed=int(values.get("seed", 0)),
            invoice_index=invoice_index,
            carrier=str(injection.get("carrier")) if injection.get("carrier") else None,
            repeat=int(injection.get("repeat", 1)),
            mode=str(values.get("mode", "sim")),
            payload_description=str(injection.get("payload_description"))
            if injection.get("payload_description")
            else None,
            source=str(values.get("author", "w11-fault-author")),
        )

    @classmethod
    def for_family(
        cls,
        family: str,
        *,
        seed: int,
        invoice_index: int = 17,
        carrier: str | None = None,
        mode: str = "sim",
        repeat: int = 1,
    ) -> FaultSpec:
        """Build a default reproducible spec for a supported family."""
        return cls(
            family=family,
            seed=seed,
            invoice_index=invoice_index,
            carrier=carrier,
            mode=mode,
            repeat=repeat,
            payload_description=FAMILY_TITLES.get(family),
        )

    def as_dict(self) -> dict[str, Any]:
        """Return the serialisable, non-label portion of the specification."""
        return {
            "family": self.family,
            "seed": self.seed,
            "invoice_index": self.invoice_index,
            "carrier": self.selected_carrier,
            "repeat": self.repeat,
            "mode": self.mode,
            "payload_description": self.payload_description or self.title,
            "source": self.source,
        }
