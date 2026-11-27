"""Deferred W11 integration point for the W08/W13 cascade comparison."""

from __future__ import annotations

import pytest


def test_rb_check_passes_and_agent_only_undo_fails_for_cascade() -> None:
    """W08 repair and W13 B1 will provide the real bundles at integration time."""
    pytest.skip("needs W08 and W13")
