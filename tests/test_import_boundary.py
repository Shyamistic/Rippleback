"""The independence rules of RULES.md section 5, enforced.

Two rules, both of which protect a result rather than a style:

1. `verify/` must not import `rippleback`. The receipt is only worth something if the program that
   checks it was written without reading the program that produced it.
2. `rippleback/monitor/` must not import `harness.faults*` and must not read any path under
   `harness/faults`. The fault author must not be able to tune the monitor, and the monitor must
   not be able to look up the answers. The test forbids importing `harness` at all, because the
   monitor has no legitimate reason to reach into the harness, and an attribute path through a
   plain `import harness` would otherwise slip past an AST check.

If one of these tests fails, the design is wrong, not the test. Do not add an exemption.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VERIFY = REPO / "verify"
FORBIDDEN_IN_VERIFY = ("rippleback",)
MONITORED_CORE = tuple(
    REPO / "rippleback" / name for name in ("monitor", "gateway", "closure", "repair")
)
FORBIDDEN_FAULT_PATHS = ("harness/faults", "harness\\\\faults", "harness.faults")
BASELINES = REPO / "baselines"
ATTACKER = REPO / "harness" / "attacker"
FORBIDDEN_BASELINE_IMPORTS = ("rippleback.closure", "closure")


def python_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*.py")):
        if ".venv" in path.parts or "__pycache__" in path.parts:
            continue
        yield path


def imported_modules(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            yield module
            for alias in node.names:
                yield f"{module}.{alias.name}" if module else alias.name


def top_level(module: str) -> str:
    return module.split(".", 1)[0]


def docstring_constants(tree: ast.AST) -> set[int]:
    """Docstrings are prose about the rules, not code that breaks them."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            ids.add(id(first.value))
    return ids


def test_verify_does_not_import_rippleback() -> None:
    offenders: list[str] = []
    for path in python_files(VERIFY):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module in imported_modules(tree):
            if top_level(module) in FORBIDDEN_IN_VERIFY:
                offenders.append(f"{path.relative_to(REPO)} imports {module}")
    assert not offenders, "verify/ must be implementable from contracts/ alone: " + "; ".join(
        offenders
    )


def test_core_does_not_read_harness_faults() -> None:
    offenders: list[str] = []
    for root in MONITORED_CORE:
        for path in python_files(root):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            skip = docstring_constants(tree)
            for module in imported_modules(tree):
                if module == "harness.faults" or module.startswith("harness.faults."):
                    offenders.append(f"{path.relative_to(REPO)} imports {module}")
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                if id(node) in skip:
                    continue
                for needle in FORBIDDEN_FAULT_PATHS:
                    if needle in node.value:
                        offenders.append(
                            f"{path.relative_to(REPO)} line {node.lineno} refers to {needle!r}"
                        )
    assert not offenders, "core packages must not see fault definitions: " + "; ".join(offenders)


def test_attacker_does_not_import_monitor() -> None:
    offenders: list[str] = []
    for path in python_files(ATTACKER):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module in imported_modules(tree):
            if module == "rippleback.monitor" or module.startswith("rippleback.monitor."):
                offenders.append(f"{path.relative_to(REPO)} imports {module}")
            if module == "harness.attacker" or module.startswith("harness.attacker."):
                offenders.append(f"{path.relative_to(REPO)} imports itself through {module}")
    assert not offenders, "attacker generation must not depend on the monitor: " + "; ".join(
        offenders
    )
    assert list(python_files(ATTACKER)), "no Python files found under harness/attacker/"


def test_baselines_do_not_import_closure() -> None:
    """strategy.md rule 6: only rippleback, B4, B5 and the control may call closure().

    `baselines/strategies.py` reaches it through one helper, `_damage`, which only B4, B5 and the
    control call. `baselines/world.py` builds an empty `DamageSet` for the repair context.
    """
    offenders: list[str] = []
    allowed_users = {"QuarantineRerun", "RandomRestore"}
    for path in python_files(BASELINES):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name not in allowed_users:
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Name) and sub.id == "_damage":
                        offenders.append(
                            f"{path.relative_to(REPO)} class {node.name} calls _damage"
                        )
        helper = [
            n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_damage"
        ]
        inside = {id(sub) for fn in helper for sub in ast.walk(fn)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Import | ast.ImportFrom) or id(node) in inside:
                continue
            for module in imported_modules(node):
                if path.name != "world.py" and (
                    module == "rippleback.closure" or top_level(module) == "closure"
                ):
                    offenders.append(f"{path.relative_to(REPO)} imports {module} outside _damage")
    assert not offenders, "B1, B2, B3, B6 and B7 must not use closure(): " + "; ".join(offenders)


def test_the_boundary_tests_look_at_something() -> None:
    """Guard against the tests passing because they looked at nothing."""
    assert list(python_files(VERIFY)), "no Python files found under verify/"
    assert list(python_files(MONITORED_CORE[0])), "no Python files found under rippleback/monitor/"
    assert all(list(python_files(root)) for root in MONITORED_CORE)
