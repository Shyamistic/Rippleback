"""Small typed values shared by the independent verifier."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

JsonObject = dict[str, Any]
CheckStatus = Literal["pass", "fail", "skipped", "warn"]


@dataclass(frozen=True)
class CheckResult:
    id: int
    name: str
    result: CheckStatus
    detail: str
    code: str | None = None
    extra: JsonObject = field(default_factory=dict)

    def as_json(self) -> JsonObject:
        value: JsonObject = {
            "id": self.id,
            "name": self.name,
            "result": self.result,
            "detail": self.detail,
        }
        if self.code is not None:
            value["code"] = self.code
        value.update(self.extra)
        return value


@dataclass(frozen=True)
class VerificationReport:
    bundle_id: str
    verdict: Literal["pass", "fail", "unreadable"]
    checks: list[CheckResult]
    warnings: list[str]
    verifier_version: str
    checked_at: str
    freshness: JsonObject = field(default_factory=lambda: {"requested": False, "result": "skipped"})

    def as_json(self) -> JsonObject:
        return {
            "schema_version": 1,
            "bundle_id": self.bundle_id,
            "verdict": self.verdict,
            "verifier_version": self.verifier_version,
            "checked_at": self.checked_at,
            "checks": [check.as_json() for check in self.checks],
            "warnings": self.warnings,
            "freshness": self.freshness,
        }
