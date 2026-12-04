"""Configuration of the console API service, read from the environment.

`RB_CONSOLE_BACKEND` chooses what the console shows: `gateway` (the real stack's control API and
ledger) or `simulation` (the repair World of `rippleback.repair`, in this process). The control
credential stays in this service and never reaches the browser.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

__all__ = ["BACKENDS", "ConfigError", "ConsoleConfig"]

BACKENDS: Final = ("simulation", "gateway")
LOOPBACK: Final = frozenset({"localhost"})
DEFAULT_CONTROL_URL: Final = "http://gateway-control:8081"


class ConfigError(ValueError):
    """The environment cannot start the service."""


@dataclass(frozen=True, slots=True)
class ConsoleConfig:
    backend: Literal["simulation", "gateway"] = "simulation"
    host: str = "127.0.0.1"
    port: int = 8100
    control_url: str = "http://gateway-control:8081"  # DEFAULT_CONTROL_URL
    control_token: str = ""
    pace_ms: int = 120  # pause between the first replayed events, so a live view can be followed
    poll_ms: int = 250  # how often the stream asks the ledger for new events
    static_dir: Path | None = None  # the built console, served from the same port
    allow_all_interfaces: bool = False  # only the demo container sets this; it publishes loopback

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ConsoleConfig:
        backend = env.get("RB_CONSOLE_BACKEND", "simulation").strip() or "simulation"
        if backend not in BACKENDS:
            raise ConfigError(f"RB_CONSOLE_BACKEND must be one of {', '.join(BACKENDS)}")
        static = env.get("RB_CONSOLE_STATIC_DIR", "").strip()
        config = cls(
            backend=backend,  # type: ignore[arg-type]
            host=env.get("RB_CONSOLE_HOST", "127.0.0.1").strip(),
            port=_integer(env, "RB_CONSOLE_PORT", 8100, 1, 65535),
            control_url=env.get("RB_CONSOLE_CONTROL_URL", DEFAULT_CONTROL_URL).strip(),
            control_token=env.get("RB_CONTROL_TOKEN", "").strip(),
            pace_ms=_integer(env, "RB_CONSOLE_PACE_MS", 120, 0, 5000),
            poll_ms=_integer(env, "RB_CONSOLE_POLL_MS", 250, 20, 10_000),
            static_dir=Path(static) if static else None,
            allow_all_interfaces=env.get("RB_CONSOLE_ALLOW_ALL_INTERFACES", "") == "1",
        )
        config.check()
        return config

    def check(self) -> None:
        """The console has controls (quarantine, approve, execute), so it listens on loopback
        unless the container sets the explicit flag and publishes the port on loopback itself."""
        if not self.allow_all_interfaces and not _is_loopback(self.host):
            raise ConfigError(
                "the console API has operator controls and listens on loopback only; "
                "set RB_CONSOLE_ALLOW_ALL_INTERFACES=1 only inside the demo container"
            )
        if self.backend == "gateway" and not self.control_token:
            raise ConfigError("RB_CONTROL_TOKEN is required for the gateway backend")


def _is_loopback(host: str) -> bool:
    if host in LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _integer(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value
