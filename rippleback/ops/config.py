"""Ops server configuration, read from environment variables.

Every setting has a safe default, so `python -m rippleback.ops` runs with no environment at all.
The names are documented for the deployment (W30) in deploy/README.md.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from mcp.server.transport_security import TransportSecuritySettings

from .backend import ALL_TOOLS

LOOPBACK_HOSTS: Final = ("127.0.0.1", "localhost", "[::1]")
BACKENDS: Final = ("slice", "simulation", "gateway")


class ConfigError(ValueError):
    """A setting is malformed. The message names the variable."""


@dataclass(frozen=True)
class SliceSettings:
    """The four-agent demo slice: G1 workload size and the pace of its continuous driver."""

    seed: int = 2026
    invoices: int = 200
    vendors: int = 40
    baseline_invoices: int = 6
    interval_s: float = 20.0
    driver: bool = True
    cycle_after_s: float = 300.0


@dataclass(frozen=True)
class OpsConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    allowed_hosts: tuple[str, ...] = ()
    backend: str = "slice"
    gateway_control_url: str | None = None
    gateway_control_token: str | None = field(default=None, repr=False)
    console_api_url: str | None = None
    sim_control_url: str | None = None
    disabled_tools: frozenset[str] = frozenset()
    spend_cap_minor: int = 0
    spend_currency: str = "USD"
    sync_timeout_s: float = 8.0
    job_timeout_s: float = 300.0
    upstream_timeout_s: float = 5.0
    max_running_jobs: int = 4
    max_queued_jobs: int = 32
    log_level: str = "INFO"
    slice: SliceSettings = field(default_factory=SliceSettings)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> OpsConfig:
        reader = _Reader(env)
        backend = reader.text("RB_OPS_BACKEND", "slice").lower()
        if backend not in BACKENDS:
            raise ConfigError("RB_OPS_BACKEND must be 'slice', 'simulation' or 'gateway'.")
        disabled = frozenset(reader.items("RB_OPS_DISABLED_TOOLS"))
        unknown = sorted(disabled - set(ALL_TOOLS))
        if unknown:
            raise ConfigError(f"RB_OPS_DISABLED_TOOLS names unknown tools: {', '.join(unknown)}.")
        hosts = tuple(host.lower() for host in reader.items("RB_OPS_ALLOWED_HOSTS"))
        return cls(
            host=reader.text("RB_OPS_HOST", "127.0.0.1"),
            port=reader.integer("RB_OPS_PORT", 8000, 1, 65535),
            allowed_hosts=() if hosts in ((), ("*",)) else hosts,
            backend=backend,
            gateway_control_url=reader.optional("RB_GATEWAY_CONTROL_URL"),
            gateway_control_token=reader.optional("RB_CONTROL_TOKEN"),
            console_api_url=reader.optional("RB_CONSOLE_API_URL"),
            sim_control_url=reader.optional("RB_SIM_CONTROL_URL"),
            disabled_tools=disabled,
            spend_cap_minor=reader.integer("RB_GLOBAL_LLM_SPEND_CAP", 0, 0, 10**12),
            spend_currency=reader.text("RB_GLOBAL_LLM_SPEND_CURRENCY", "USD").upper(),
            sync_timeout_s=reader.number("RB_OPS_SYNC_TIMEOUT_S", 8.0),
            job_timeout_s=reader.number("RB_OPS_JOB_TIMEOUT_S", 300.0),
            upstream_timeout_s=reader.number("RB_OPS_UPSTREAM_TIMEOUT_S", 5.0),
            max_running_jobs=reader.integer("RB_OPS_MAX_RUNNING_JOBS", 4, 1, 64),
            max_queued_jobs=reader.integer("RB_OPS_MAX_QUEUED_JOBS", 32, 0, 1000),
            log_level=reader.text("RB_OPS_LOG_LEVEL", "INFO").upper(),
            slice=SliceSettings(
                seed=reader.integer("RB_OPS_SLICE_SEED", 2026, 0, 2**31),
                invoices=reader.integer("RB_OPS_SLICE_INVOICES", 200, 1, 2000),
                vendors=reader.integer("RB_OPS_SLICE_VENDORS", 40, 1, 500),
                baseline_invoices=reader.integer("RB_OPS_SLICE_BASELINE_INVOICES", 6, 0, 200),
                interval_s=reader.number("RB_OPS_SLICE_INTERVAL_S", 20.0),
                driver=reader.flag("RB_OPS_SLICE_DRIVER", True),
                cycle_after_s=reader.number("RB_OPS_SLICE_CYCLE_AFTER_S", 300.0),
            ),
        )


def transport_security(config: OpsConfig) -> TransportSecuritySettings:
    """Decision OPS-04: always explicit, so a loopback bind never turns on 421 and 403 answers.

    With no allowed hosts (the default, and what the public deployment uses) the SDK's Host and
    Origin checks are off: Caddy is the only ingress and the endpoint holds no credentials a
    rebinding page could steal. A host list turns the checks on for those hosts, their http and
    https origins, and loopback.
    """
    if not config.allowed_hosts:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    hosts: list[str] = []
    origins: list[str] = []
    for host in (*config.allowed_hosts, *LOOPBACK_HOSTS):
        hosts.extend((host, f"{host}:*"))
        for scheme in ("https", "http"):
            origins.extend((f"{scheme}://{host}", f"{scheme}://{host}:*"))
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


class _Reader:
    def __init__(self, env: Mapping[str, str]) -> None:
        self._env = env

    def optional(self, name: str) -> str | None:
        value = self._env.get(name, "").strip()
        return value or None

    def text(self, name: str, default: str) -> str:
        return self.optional(name) or default

    def items(self, name: str) -> list[str]:
        return [part.strip() for part in self._env.get(name, "").split(",") if part.strip()]

    def integer(self, name: str, default: int, low: int, high: int) -> int:
        raw = self.optional(name)
        if raw is None:
            return default
        try:
            value = int(raw)
        except ValueError:
            raise ConfigError(f"{name} must be a whole number.") from None
        if not low <= value <= high:
            raise ConfigError(f"{name} must be between {low} and {high}.")
        return value

    def number(self, name: str, default: float) -> float:
        raw = self.optional(name)
        if raw is None:
            return default
        try:
            value = float(raw)
        except ValueError:
            raise ConfigError(f"{name} must be a number of seconds.") from None
        if not 0 < value <= 86_400:
            raise ConfigError(f"{name} must be more than 0 and at most 86400 seconds.")
        return value

    def flag(self, name: str, default: bool) -> bool:
        raw = self.optional(name)
        if raw is None:
            return default
        lowered = raw.lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
        raise ConfigError(f"{name} must be true or false.")
