"""Network-free checks for the pinned source registry."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

CORPORA = Path(__file__).resolve().parents[2] / "harness" / "faults" / "corpora"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED = {
    "name",
    "source_kind",
    "url",
    "version",
    "version_type",
    "license",
    "redistribution",
    "citation",
    "families",
    "extract",
    "artifacts",
}


def _registry() -> dict[str, Any]:
    return json.loads((CORPORA / "sources.json").read_text(encoding="utf-8"))


def test_every_source_has_a_fetcher_and_pinned_digest() -> None:
    registry = _registry()
    assert len(registry) == 19
    for source_id, source in registry.items():
        assert set(source) >= _REQUIRED
        assert (CORPORA / f"fetch_{source_id}.py").is_file()
        assert source["families"] == sorted(source["families"])
        assert source["artifacts"]
        for artifact in source["artifacts"]:
            assert _SHA256.fullmatch(artifact["sha256"])
            assert artifact["url"].startswith(("https://", "http://"))
            assert artifact["path"]


def test_registry_documents_uncertain_licences() -> None:
    registry = _registry()
    uncertain = {
        source_id for source_id, source in registry.items() if "Unverified" in source["license"]
    }
    assert uncertain == {
        "mcpvenom",
        "mcp_injection_experiments",
        "who_when",
        "mast_repo",
        "memory_rollback",
        "memtx",
    }
