"""Per-class hold windows for the outbox (W19, plan section 3.9, Theorem 3).

An effect waits in the outbox for a hold window H before it is released. H is set per effect
class, not once for everything: a payout, an outbound email and a published report have different
detection latencies and different costs of waiting. The plan's classes are

    pay      external payouts (`bank.payout`)
    mail     outbound email (`mail.send`)
    report   report publication (`report.publish`)

Resolving a window for an effect, first match wins:

1. `hold_for` given on the submission (the caller knows better);
2. the outbox's per-kind override (`Outbox(holds=...)`, kept as it was);
3. the class window, when the kind belongs to a class that has one;
4. `default` for any other irreversible effect (an unclassified third-party tool is held, plan
   section 3.9, "held until classified");
5. no hold, for effects that are not irreversible.

`HoldPolicy.from_config` reads a plain mapping and `from_env` reads it as JSON from
`RB_HOLD_WINDOWS`, for example `{"default_s": 30, "windows_s": {"pay": 60, "mail": 120}}`.
`rippleback.effects.theorem3` sizes the windows from measured detection latency.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final

DEFAULT_HOLD: Final = timedelta(seconds=30)
DEFAULT_KINDS: Final[Mapping[str, str]] = {
    "bank.payout": "pay",
    "mail.send": "mail",
    "report.publish": "report",
}
ENV_NAME: Final = "RB_HOLD_WINDOWS"


class HoldConfigError(ValueError):
    """The hold-window configuration is not usable."""


@dataclass(frozen=True)
class HoldPolicy:
    """Hold windows by effect class, with the kind-to-class map and a default."""

    windows: Mapping[str, timedelta] = field(default_factory=dict)
    kinds: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_KINDS))
    default: timedelta = DEFAULT_HOLD

    def __post_init__(self) -> None:
        for name, window in (*self.windows.items(), ("default", self.default)):
            if window < timedelta(0):
                raise HoldConfigError(f"hold window {name!r} must not be negative")

    def effect_class(self, kind: str) -> str | None:
        """The hold class of an effect kind, or None for an unclassified kind."""
        return self.kinds.get(kind)

    def window_for(self, kind: str, effect_class: str) -> timedelta:
        """The hold for an effect of this kind whose reversibility class is `effect_class`."""
        hold_class = self.kinds.get(kind)
        if hold_class is not None and hold_class in self.windows:
            return self.windows[hold_class]
        return self.default if effect_class == "irreversible" else timedelta(0)

    def describe(self) -> dict[str, Any]:
        return {
            "default_s": self.default.total_seconds(),
            "windows_s": {k: v.total_seconds() for k, v in sorted(self.windows.items())},
            "kinds": dict(sorted(self.kinds.items())),
        }

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> HoldPolicy:
        unknown = set(config) - {"default_s", "windows_s", "kinds"}
        if unknown:
            raise HoldConfigError(f"unknown hold settings: {', '.join(sorted(unknown))}")
        windows = {
            str(name): _seconds(f"windows_s.{name}", value)
            for name, value in dict(config.get("windows_s") or {}).items()
        }
        kinds = dict(DEFAULT_KINDS)
        kinds.update({str(k): str(v) for k, v in dict(config.get("kinds") or {}).items()})
        stray = sorted(c for c in windows if c not in set(kinds.values()))
        if stray:
            raise HoldConfigError(f"windows for classes no kind belongs to: {', '.join(stray)}")
        default = DEFAULT_HOLD
        if "default_s" in config:
            default = _seconds("default_s", config["default_s"])
        return cls(windows, kinds, default)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> HoldPolicy:
        raw = env.get(ENV_NAME, "").strip()
        if not raw:
            return cls()
        try:
            config = json.loads(raw)
        except json.JSONDecodeError as error:
            raise HoldConfigError(f"{ENV_NAME} is not JSON") from error
        if not isinstance(config, dict):
            raise HoldConfigError(f"{ENV_NAME} must be a JSON object")
        return cls.from_config(config)


def _seconds(name: str, value: object) -> timedelta:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise HoldConfigError(f"{name} must be a number of seconds")
    if value < 0:
        raise HoldConfigError(f"{name} must not be negative")
    return timedelta(seconds=float(value))
