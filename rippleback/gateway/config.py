"""Gateway settings, read from the environment. No credential has a default.

RB_GATEWAY_ID           token audience and gateway identifier (default rb-gw-dev-1)
RB_AGENT_HOST/PORT      agent listener (default 127.0.0.1:8080)
RB_CONTROL_HOST/PORT    control listener (default 127.0.0.1:8081); compose binds it to the
                        gateway's ops_net alias so agents cannot reach it
RB_CONTROL_TOKEN        bearer credential for the control API; unset disables the API
RB_SIGNING_KEY          base64 32-byte Ed25519 seed for agent tokens; unset generates one
RB_SIGNING_KEY_FILE     a file holding that seed, used when RB_SIGNING_KEY is unset; the gateway
                        creates it (mode 600) when it is missing, so tokens survive a restart
RB_PG_DSN               PostgreSQL DSN of the ledger; unset keeps the ledger in memory
RB_LEDGER_SYNC         1 to wait for the WAL flush on every append (default: group commit)
RB_WORKLOAD_SEED       seed of the finance workload; set, the gateway runs the monitor with that
                        seed's canaries and primes it from the vendor master at start
RB_IMPLICIT_IDLE_SECONDS  an implicit-task session (implicit.py) ends after this many seconds
                        without a request (default 120)
RB_SEED                 seed for identifiers (default "dev"); logged at start
RB_UPSTREAMS            name=url[;untrusted][;mode=auto|legacy|2026-07-28], comma-separated
RB_UPSTREAM_TOKEN_<NAME> the gateway's own credential for that tool server
RB_TRUSTED_PROXIES      peers whose X-Forwarded-For is believed, comma-separated
RB_ALLOWED_ORIGINS      Origin values the agent listener accepts (default none)
RB_RESOLVE_SOURCES      1 to reverse-resolve request sources to container names
RB_LOG_LEVEL            default INFO
"""

from __future__ import annotations

import base64
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from .upstream import UpstreamConfig

_MODES = ("auto", "legacy", "2026-07-28")


def _list(value: str | None) -> frozenset[str]:
    return frozenset(item.strip() for item in (value or "").split(",") if item.strip())


def parse_upstreams(value: str | None, env: Mapping[str, str]) -> tuple[UpstreamConfig, ...]:
    configs: list[UpstreamConfig] = []
    for item in (value or "").split(","):
        if not item.strip():
            continue
        name, _, rest = item.strip().partition("=")
        parts = [part.strip() for part in rest.split(";")]
        url, options = parts[0], parts[1:]
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name) or not url.startswith(
            ("http://", "https://")
        ):
            raise ValueError(f"RB_UPSTREAMS entry {item.strip()!r} is not name=url")
        mode = "2026-07-28"
        for option in options:
            if option.startswith("mode="):
                mode = option[5:]
        if mode not in _MODES:
            raise ValueError(f"RB_UPSTREAMS mode {mode!r} is not one of {_MODES}")
        token = env.get("RB_UPSTREAM_TOKEN_" + re.sub(r"[^A-Z0-9]", "_", name.upper()))
        trusted = "untrusted" not in options
        configs.append(UpstreamConfig(name, url, trusted, mode, token or None))
    return tuple(configs)


def signing_key_from_file(path: str) -> str:
    """The seed in `path`, written there first (owner-only) when the file does not exist."""
    try:
        with open(path, encoding="ascii") as handle:
            return handle.read().strip()
    except FileNotFoundError:
        seed = base64.b64encode(os.urandom(32)).decode("ascii")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(seed + "\n")
        return seed


@dataclass(frozen=True)
class GatewaySettings:
    gateway_id: str = "rb-gw-dev-1"
    agent_host: str = "127.0.0.1"
    agent_port: int = 8080
    control_host: str = "127.0.0.1"
    control_port: int = 8081
    control_token: str | None = None
    signing_key: str | None = None
    seed: str = "dev"
    upstreams: tuple[UpstreamConfig, ...] = ()
    trusted_proxies: frozenset[str] = frozenset()
    allowed_origins: frozenset[str] = frozenset()
    resolve_sources: bool = False
    log_level: str = "INFO"
    pg_dsn: str | None = None
    ledger_sync: bool = False
    workload_seed: int | None = None
    implicit_idle_seconds: float = 120.0
    effects_url: str | None = None
    bank_url: str | None = None
    release_interval: float = 1.0
    honeypot_key: str | None = None

    @staticmethod
    def event_loop() -> str:
        """uvicorn's `loop` setting. On Windows the selector loop answers loopback requests about
        0.75 ms sooner than the default proactor loop; the gateway starts no subprocesses, which
        is what the proactor loop is needed for. It is limited to 512 sockets, which matters only
        for a Windows development run; containers run Linux."""
        return "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> GatewaySettings:
        settings = cls(
            gateway_id=env.get("RB_GATEWAY_ID", cls.gateway_id),
            agent_host=env.get("RB_AGENT_HOST", cls.agent_host),
            agent_port=int(env.get("RB_AGENT_PORT", cls.agent_port)),
            control_host=env.get("RB_CONTROL_HOST", cls.control_host),
            control_port=int(env.get("RB_CONTROL_PORT", cls.control_port)),
            control_token=env.get("RB_CONTROL_TOKEN") or None,
            signing_key=env.get("RB_SIGNING_KEY")
            or (
                signing_key_from_file(env["RB_SIGNING_KEY_FILE"])
                if env.get("RB_SIGNING_KEY_FILE")
                else None
            ),
            seed=env.get("RB_SEED", cls.seed),
            upstreams=parse_upstreams(env.get("RB_UPSTREAMS"), env),
            trusted_proxies=_list(env.get("RB_TRUSTED_PROXIES")),
            allowed_origins=_list(env.get("RB_ALLOWED_ORIGINS")),
            resolve_sources=env.get("RB_RESOLVE_SOURCES", "") in ("1", "true", "yes"),
            log_level=env.get("RB_LOG_LEVEL", cls.log_level).upper(),
            pg_dsn=env.get("RB_PG_DSN") or None,
            ledger_sync=env.get("RB_LEDGER_SYNC", "") in ("1", "true", "yes"),
            workload_seed=int(env["RB_WORKLOAD_SEED"]) if env.get("RB_WORKLOAD_SEED") else None,
            implicit_idle_seconds=float(
                env.get("RB_IMPLICIT_IDLE_SECONDS", cls.implicit_idle_seconds)
            ),
            effects_url=env.get("RB_EFFECTS_ADMIN_URL") or None,
            bank_url=env.get("RB_BANK_URL") or None,
            release_interval=float(env.get("RB_RELEASE_INTERVAL", "1.0")),
            honeypot_key=env.get("RB_HONEYPOT_KEY") or None,
        )
        # The gateway routes a request to the agent or the control API by the local port it
        # arrived on (app.py), so the two listeners must differ in port, not only in address.
        if settings.agent_port == settings.control_port:
            raise ValueError("the agent and control listeners must use different ports")
        return settings
