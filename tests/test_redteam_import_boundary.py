"""The Rippleback implementation must not depend on the red-team harness."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_rippleback_does_not_import_redteam() -> None:
    offenders: list[str] = []
    for path in (ROOT / "rippleback").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                modules = [node.module]
            if any(
                module == "harness.redteam" or module.startswith("harness.redteam.")
                for module in modules
            ):
                offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, "rippleback must remain independent of harness.redteam: " + ", ".join(
        offenders
    )
