"""Reserved interface for the later Docker-mode campaign runner."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def run_docker_campaign(*, output: str | Path, **_options: object) -> dict[str, Any]:
    """Run the same campaign contract against Docker once the real stack is wired."""
    raise NotImplementedError(
        "Docker campaign mode is pending R2a: replace simulation World jobs "
        "without changing metrics"
    )


__all__ = ["run_docker_campaign"]
