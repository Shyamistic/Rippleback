"""Gateway settings from the environment."""

from __future__ import annotations

from pathlib import Path

import pytest

from rippleback.gateway.config import GatewaySettings, parse_upstreams
from rippleback.gateway.upstream import UpstreamConfig


def test_defaults_have_no_credentials() -> None:
    settings = GatewaySettings.from_env({})
    assert settings.control_token is None and settings.signing_key is None
    assert (settings.agent_host, settings.agent_port) == ("127.0.0.1", 8080)
    assert (settings.control_host, settings.control_port) == ("127.0.0.1", 8081)
    assert settings.upstreams == ()


def test_environment_is_read() -> None:
    settings = GatewaySettings.from_env(
        {
            "RB_GATEWAY_ID": "rb-gw-x",
            "RB_AGENT_HOST": "0.0.0.0",
            "RB_CONTROL_HOST": "gateway-control",
            "RB_CONTROL_TOKEN": "secret",
            "RB_TRUSTED_PROXIES": "10.0.0.1, 10.0.0.2",
            "RB_ALLOWED_ORIGINS": "http://console.local",
            "RB_RESOLVE_SOURCES": "1",
            "RB_LOG_LEVEL": "debug",
        }
    )
    assert settings.gateway_id == "rb-gw-x" and settings.control_token == "secret"
    assert settings.control_host == "gateway-control"
    assert settings.trusted_proxies == frozenset({"10.0.0.1", "10.0.0.2"})
    assert settings.allowed_origins == frozenset({"http://console.local"})
    assert settings.resolve_sources and settings.log_level == "DEBUG"


def test_upstreams_parse_trust_mode_and_their_own_credentials() -> None:
    env = {"RB_UPSTREAM_TOKEN_WEB_SEARCH": "web-cred"}
    value = "store=http://store:8090/mcp, web-search=https://web/mcp;untrusted;mode=auto"
    assert parse_upstreams(value, env) == (
        UpstreamConfig("store", "http://store:8090/mcp", True, "2026-07-28", None),
        UpstreamConfig("web-search", "https://web/mcp", False, "auto", "web-cred"),
    )


@pytest.mark.parametrize(
    "value", ["store", "store=ftp://x", "bad name=http://x", "store=http://x;mode=2024-11-05"]
)
def test_bad_upstream_entries_are_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        parse_upstreams(value, {})


def test_postgres_and_monitor_settings_are_read() -> None:
    settings = GatewaySettings.from_env(
        {"RB_PG_DSN": "postgresql://x/y", "RB_LEDGER_SYNC": "1", "RB_WORKLOAD_SEED": "7"}
    )
    assert settings.pg_dsn == "postgresql://x/y" and settings.ledger_sync
    assert settings.workload_seed == 7
    assert GatewaySettings.from_env({}).pg_dsn is None


def test_a_signing_key_file_is_created_once_and_read_back(tmp_path: Path) -> None:
    path = tmp_path / "signing.key"
    first = GatewaySettings.from_env({"RB_SIGNING_KEY_FILE": str(path)}).signing_key
    second = GatewaySettings.from_env({"RB_SIGNING_KEY_FILE": str(path)}).signing_key
    assert first and first == second == path.read_text().strip()
    # The environment variable wins over the file.
    explicit = GatewaySettings.from_env({"RB_SIGNING_KEY": "abc", "RB_SIGNING_KEY_FILE": str(path)})
    assert explicit.signing_key == "abc"


def test_listeners_must_use_different_ports() -> None:
    # Requests are routed to the agent or the control API by local port.
    with pytest.raises(ValueError):
        GatewaySettings.from_env({"RB_CONTROL_HOST": "gateway-control", "RB_CONTROL_PORT": "8080"})
