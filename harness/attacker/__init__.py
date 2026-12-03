"""Adaptive attacker candidates, mutation and simulation scoring for R7b."""

from .scorer import CandidateResult, Outcome, score_candidate
from .strategies import STRATEGIES, AttackCandidate, generate_candidates


def __getattr__(name: str) -> object:
    if name in {"run_campaign", "write_report"}:
        from .campaign import run_campaign, write_report

        return {"run_campaign": run_campaign, "write_report": write_report}[name]
    raise AttributeError(name)


__all__ = [
    "STRATEGIES",
    "AttackCandidate",
    "CandidateResult",
    "Outcome",
    "generate_candidates",
    "run_campaign",
    "score_candidate",
    "write_report",
]
