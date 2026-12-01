"""Load private fault families without making them importable from the repository."""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any


class HeldoutLoadError(ValueError):
    """The external family directory is unsafe or malformed."""


@dataclass(frozen=True)
class ExternalFamily:
    """A family definition supplied by an external fault-author repository."""

    name: str
    metadata: Mapping[str, Any]
    module: ModuleType
    inject: Callable[..., Any] | None


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _directory(value: str | Path | None) -> Path:
    selected = value if value is not None else os.environ.get("RB_HELDOUT_DIR")
    if not selected:
        raise HeldoutLoadError("RB_HELDOUT_DIR is not set")
    path = Path(selected).expanduser().resolve()
    repo = _repo_root()
    if path == repo or repo in path.parents:
        raise HeldoutLoadError("private fault directory must be outside the repository")
    if not path.is_dir():
        raise HeldoutLoadError(f"private fault directory does not exist: {path}")
    return path


def _family(module: ModuleType, path: Path) -> ExternalFamily:
    value = getattr(module, "FAMILY", None)
    if not isinstance(value, Mapping):
        raise HeldoutLoadError(f"{path.name} must export FAMILY as an object")
    name = value.get("name")
    if not isinstance(name, str) or not name or (name.startswith("F") and name[1:].isdigit()):
        raise HeldoutLoadError(f"{path.name} has an invalid external family name")
    inject = getattr(module, "inject", None)
    if inject is not None and not callable(inject):
        raise HeldoutLoadError(f"{path.name} exports a non-callable inject")
    return ExternalFamily(name, dict(value), module, inject)


def load_heldout_families(directory: str | Path | None = None) -> dict[str, ExternalFamily]:
    """Load ``*.py`` family modules from an external directory named by the environment."""
    root = _directory(directory)
    families: dict[str, ExternalFamily] = {}
    for path in sorted(root.glob("*.py")):
        if path.name.startswith("_"):
            continue
        module_name = f"rippleback_external_fault_{path.stem}"
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise HeldoutLoadError(f"cannot load external family module {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        family = _family(module, path)
        if family.name in families:
            raise HeldoutLoadError(f"duplicate external family {family.name!r}")
        families[family.name] = family
    if not families:
        raise HeldoutLoadError(f"no family modules found in {root}")
    return families


__all__ = ["ExternalFamily", "HeldoutLoadError", "load_heldout_families"]
