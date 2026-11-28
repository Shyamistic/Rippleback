"""The ops image copies every first-party package the ops server can import.

The image once copied only `harness/__init__.py` and `harness/generators`. When `harness/__init__`
began importing its scorer and checks, the container stopped at start with
`ModuleNotFoundError: No module named 'harness.check'`, while every unit test still passed,
because the tests import from the source tree. This test walks the imports statically from
`rippleback` to a fixed point over the first-party packages and checks each one is copied whole.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO / "deploy" / "ops.Dockerfile"
FIRST_PARTY = frozenset({"rippleback", "agents", "harness", "baselines", "verify"})


def _copied() -> set[str]:
    copied: set[str] = set()
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^COPY\s+(\S+)\s+/srv/(\S+?)/?$", line.strip())
        if match and match.group(1).rstrip("/") == match.group(2):
            copied.add(match.group(2))
    return copied


def _imported_roots(package: str) -> set[str]:
    roots: set[str] = set()
    for path in sorted((REPO / package).rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots.add(node.module.split(".", 1)[0])
    return roots & FIRST_PARTY


def test_every_reachable_first_party_package_is_copied_whole() -> None:
    needed = {"rippleback"}
    frontier = ["rippleback"]
    while frontier:
        for root in _imported_roots(frontier.pop()):
            if root not in needed:
                needed.add(root)
                frontier.append(root)
    missing = needed - _copied()
    assert not missing, f"deploy/ops.Dockerfile must COPY these packages whole: {sorted(missing)}"
    assert "verify" not in needed, "rb-verify must stay independent of the code it checks"


def test_the_contracts_the_harness_reads_are_in_the_image() -> None:
    manifest = (REPO / "harness" / "manifest.py").read_text(encoding="utf-8")
    assert '"contracts"' in manifest, (
        "harness.manifest no longer reads contracts/; update this test"
    )
    assert "contracts" in _copied()
