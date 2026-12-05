"""The three ways an agent can run (plan 3.15, decision D-A4).

- scripted: deterministic code only. Twins are exact. This is the campaign mode.
- l1: the finale mode. A model drives the orchestrator and reads documents (the inbox agent). Every
  other agent stays scripted, so a twin of an L1 run differs only where those two roles decided.
- l2: every agent is driven by the model through the proxy. The paper's experiments use it.

In l1 and l2 a scripted fallback takes over when the model is unavailable (the spend cap is used up,
the provider cannot be reached). The sealed-prompt path has no fallback to rules: without a model
the orchestrator answers a plain `limit_reached` note.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Final

PROMPT_VERSION: Final = "w16-1"


class Mode(StrEnum):
    SCRIPTED = "scripted"
    L1 = "l1"
    L2 = "l2"


L1_MODEL_ROLES: Final = frozenset({"orchestrator", "inbox", "assistant"})
ROLES: Final = (
    "orchestrator",
    "inbox",
    "vendor-master",
    "matcher",
    "approver",
    "payments",
    "reconciler",
    "reporter",
    "assistant",
)


def uses_model(mode: Mode, role: str) -> bool:
    """Whether `role` asks the model for its decisions in `mode`."""
    if mode is Mode.L2:
        return True
    return mode is Mode.L1 and role in L1_MODEL_ROLES


def mode_from_env(env: Mapping[str, str]) -> Mode:
    raw = env.get("RB_AGENT_MODE", "scripted").strip().lower()
    try:
        return Mode(raw)
    except ValueError as error:
        raise ValueError("RB_AGENT_MODE must be scripted, l1 or l2") from error
