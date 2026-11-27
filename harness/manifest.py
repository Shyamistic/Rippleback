"""Load and seal fault manifests at the harness boundary.

The manifest is the fault author's input.  Its ground-truth labels are intentionally hidden from
callers until they explicitly reveal them after a run.  The monitor never imports this module.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

from jsonschema import Draft202012Validator, FormatChecker


class ManifestError(ValueError):
    """Base class for malformed or unavailable manifest data."""


class ManifestValidationError(ManifestError):
    """The manifest does not satisfy the frozen manifest schema."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("manifest validation failed: " + "; ".join(errors))


class ManifestSealedError(ManifestError):
    """Ground-truth labels were requested before the harness was allowed to reveal them."""


_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "contracts" / "manifest.schema.json"
_ONSET_FIELDS = ("at_invoice_index", "at_second", "after_task_role")
_FAMILY_PATTERN = re.compile(r"^(?:F(?:0[1-9]|1[0-6])|HELDOUT_[A-Z0-9_]{1,32})$")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"cannot read manifest {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ManifestError("manifest root must be a JSON object")
    return value


def _schema() -> dict[str, Any]:
    try:
        value = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"cannot read manifest schema {_SCHEMA_PATH}: {exc}") from exc
    if not isinstance(value, dict):
        raise ManifestError("manifest schema root must be a JSON object")
    return value


def validate_manifest(value: Mapping[str, Any]) -> None:
    """Validate a manifest against the contract and its harness-level invariants.

    This function deliberately validates labels but does not interpret them.  Callers that need
    labels from a sealed manifest must use :meth:`Manifest.reveal` explicitly.
    """
    instance = copy.deepcopy(dict(value))
    validator = Draft202012Validator(_schema(), format_checker=FormatChecker())
    schema_errors = sorted(
        validator.iter_errors(instance), key=lambda error: list(error.absolute_path)
    )
    errors = [
        f"{'.'.join(str(part) for part in error.absolute_path) or '<root>'}: {error.message}"
        for error in schema_errors
    ]
    if errors:
        raise ManifestValidationError(errors)

    family = str(instance["family"])
    if _FAMILY_PATTERN.fullmatch(family) is None:
        raise ManifestValidationError(["family: invalid family identifier"])

    onset = instance["injection"]["onset"]
    if sum(onset[field] is not None for field in _ONSET_FIELDS) != 1:
        raise ManifestValidationError(["injection.onset: exactly one onset field must be non-null"])

    ground_truth = instance["ground_truth"]
    tainted = {(item["kind"], item["name"]) for item in ground_truth["intended_tainted"]}
    clean = {(item["kind"], item["name"]) for item in ground_truth["intended_clean"]}
    if tainted & clean:
        overlap = sorted(tainted & clean)
        raise ManifestValidationError([f"ground_truth: tainted and clean overlap: {overlap}"])


@dataclass(frozen=True)
class Manifest:
    """An immutable, schema-validated manifest with an explicit label reveal step."""

    _data: dict[str, Any] = field(repr=False)
    _labels_revealed: bool = field(default=False, repr=False)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any], *, reveal_ground_truth: bool = False) -> Self:
        data = copy.deepcopy(dict(value))
        validate_manifest(data)
        return cls(data, reveal_ground_truth or not bool(data["sealed"]))

    @classmethod
    def from_path(cls, path: str | Path, *, reveal_ground_truth: bool = False) -> Self:
        return cls.from_mapping(_read_json(Path(path)), reveal_ground_truth=reveal_ground_truth)

    @property
    def manifest_id(self) -> str:
        return str(self._data["manifest_id"])

    @property
    def family(self) -> str:
        return str(self._data["family"])

    @property
    def seed(self) -> int:
        return int(self._data["seed"])

    @property
    def sealed(self) -> bool:
        return bool(self._data["sealed"])

    @property
    def labels_revealed(self) -> bool:
        return self._labels_revealed

    @property
    def ground_truth(self) -> dict[str, Any]:
        """Return a copy of labels, refusing access while a manifest remains sealed."""
        if self.sealed and not self._labels_revealed:
            raise ManifestSealedError(
                "ground truth for manifest "
                f"{self.manifest_id} is sealed; call reveal() after the run"
            )
        return copy.deepcopy(self._data["ground_truth"])

    def reveal(self) -> Self:
        """Return a label-visible copy for post-run scoring."""
        return type(self)(copy.deepcopy(self._data), True)

    def as_dict(self, *, reveal_ground_truth: bool = False) -> dict[str, Any]:
        """Return public metadata, or all labels when explicitly revealed."""
        reveal = reveal_ground_truth or self._labels_revealed or not self.sealed
        result = copy.deepcopy(self._data)
        if not reveal:
            result.pop("ground_truth", None)
        return result

    def public_dict(self) -> dict[str, Any]:
        """Return the manifest view safe to hand to a running agent or monitor."""
        return self.as_dict(reveal_ground_truth=False)

    def __getitem__(self, key: str) -> object:
        if key == "ground_truth":
            return self.ground_truth
        if key not in self._data:
            raise KeyError(key)
        return copy.deepcopy(self._data[key])

    def __contains__(self, key: object) -> bool:
        return key in self._data and (
            key != "ground_truth" or self._labels_revealed or not self.sealed
        )

    def __iter__(self) -> Iterator[str]:
        return iter(self.as_dict())

    def __len__(self) -> int:
        return len(self.as_dict())


def load_manifest(path: str | Path, *, reveal_ground_truth: bool = False) -> Manifest:
    """Read, validate and return one manifest.

    ``reveal_ground_truth`` is intended for a scorer or verifier after a run.  The default keeps a
    sealed manifest's labels unavailable even though the JSON file itself contains them.
    """
    return Manifest.from_path(path, reveal_ground_truth=reveal_ground_truth)


def manifest_from_dict(value: Mapping[str, Any], *, reveal_ground_truth: bool = False) -> Manifest:
    """Build a validated manifest from an in-memory JSON object."""
    return Manifest.from_mapping(value, reveal_ground_truth=reveal_ground_truth)
