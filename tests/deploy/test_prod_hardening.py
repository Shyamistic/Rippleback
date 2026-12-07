"""R12: every production service restarts, reports health and has a memory limit, a watchdog
restarts the unhealthy ones, and the fallback script dry-runs. These read the compose files and
run the script with -DryRun; nothing here starts a container or touches the VM."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
ONE_SHOT = {"seed"}  # runs once and exits, so it has no health to report
MIB = 1024 * 1024
BUDGET_MIB = (
    3328  # a 4 GB VM leaves 0.75 GB for the OS and Docker; limits are caps, not reservations
)


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!reset", lambda loader, node: None)
Loader.add_constructor("!override", lambda loader, node: loader.construct_sequence(node))


def merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def services() -> dict[str, dict[str, Any]]:
    docs = [
        yaml.load((DEPLOY / name).read_text("utf-8"), Loader=Loader)
        for name in ("compose.yaml", "prod/compose.yaml")
    ]
    merged: dict[str, dict[str, Any]] = {}
    for doc in docs:
        for name, service in doc["services"].items():
            merged[name] = merge(merged.get(name, {}), service)
    return merged


def megabytes(text: str) -> int:
    value = text.lower()
    return int(value[:-1]) * (1024 if value.endswith("g") else 1)


def test_every_prod_service_restarts_reports_health_and_has_a_memory_limit() -> None:
    found = services()
    for name, service in found.items():
        if name in ONE_SHOT:
            assert service.get("restart") == "no", name
            continue
        assert service.get("restart") in ("unless-stopped", "always"), f"{name}: restart policy"
        assert service.get("healthcheck", {}).get("test"), f"{name}: healthcheck"
        assert service.get("mem_limit"), f"{name}: memory limit"
    total = sum(
        megabytes(str(s["mem_limit"]))
        for n, s in found.items()
        if "mem_limit" in s and n not in ONE_SHOT
    )
    assert total <= BUDGET_MIB, f"memory limits add up to {total} MiB, over {BUDGET_MIB} MiB"


def test_a_watchdog_restarts_unhealthy_containers_and_reaches_nothing_else() -> None:
    watchdog = services()["watchdog"]
    assert watchdog["network_mode"] == "none"
    assert not watchdog.get("ports")
    script = (DEPLOY / "prod" / "watchdog.sh").read_text("utf-8")
    assert "health=unhealthy" in script and "docker restart" in script
    assert any("watchdog.sh" in str(v) for v in watchdog["volumes"])


def powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(powershell() is None, reason="needs PowerShell")
@pytest.mark.parametrize("target", ["simulation", "gateway"])
def test_the_fallback_script_dry_runs_both_ways(target: str) -> None:
    shell = powershell()
    assert shell is not None
    done = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-File",
            str(DEPLOY / "prod" / "fallback-to-simulation.ps1"),
            "-DryRun",
            "-To",
            target,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "DRY RUN" in done.stdout
    assert "RB_OPS_BACKEND=$To".replace("$To", target) in done.stdout
    assert "up -d --no-build --no-deps --force-recreate ops" in done.stdout
    assert "ssh" not in done.stdout.lower().replace("sshd", "")


def test_the_watchdog_restarts_a_gateway_whose_healthz_is_slow_without_python() -> None:
    """Live bug 4: /healthz took 4.9 s while the container reported healthy."""
    script = (DEPLOY / "prod" / "watchdog.sh").read_text("utf-8")
    assert "/dev/tcp/127.0.0.1/8080" in script and "GET /healthz" in script
    assert "RB_WATCHDOG_SLOW_MS:-2000" in script and "RB_WATCHDOG_SLOW_ROUNDS:-3" in script
    assert "python" not in script.replace("no python", "")
    assert "docker restart" in script


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
@pytest.mark.parametrize(
    ("took_ms", "exit_code", "restarts"),
    [("3500", "0", 1), ("50", "0", 0), ("", "124", 1), ("", "3", 0)],
)
def test_the_watchdog_counts_three_slow_probes_in_a_row_with_a_fake_docker(
    tmp_path: Path, took_ms: str, exit_code: str, restarts: int
) -> None:
    shim = tmp_path / "docker"
    log = tmp_path / "restarts.log"
    shim.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  ps) exit 0 ;;\n"
        "  inspect) echo healthy ;;\n"
        '  exec) [ -n "$FAKE_MS" ] && echo "$FAKE_MS"; exit "$FAKE_RC" ;;\n'
        '  restart) echo "$@" >> "$FAKE_LOG" ;;\n'
        "esac\n",
        "utf-8",
    )
    shim.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "FAKE_MS": took_ms,
        "FAKE_RC": exit_code,
        "FAKE_LOG": str(log),
        "RB_WATCHDOG_PREFIX": "rb-t",
        "RB_WATCHDOG_INTERVAL_S": "0",
        "RB_WATCHDOG_MAX_ROUNDS": "4",
        "RB_WATCHDOG_STATE_DIR": str(tmp_path / "state"),
    }
    done = subprocess.run(
        ["sh", str(DEPLOY / "prod" / "watchdog.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    lines = log.read_text("utf-8").splitlines() if log.exists() else []
    assert len(lines) == restarts, (done.stdout, lines)
    assert all("rb-t-gateway" in line for line in lines)
