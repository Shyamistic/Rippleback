"""Drive the dev compose stack from the host: environment file, up and down, exec, workers."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import secrets
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
PROJECT = "rb-r2a"
ENV_FILE = REPO / "deploy" / "stack.env"  # gitignored (*.env)
ROLES = ("matcher", "approver", "payments", "reconciler-reporter")

DEFAULTS = {
    "RB_CONTAINER_PREFIX": PROJECT,
    "RB_PG_PORT": "55412",
    "RB_GATEWAY_PORT": "18510",
    "RB_BANK_PORT": "18511",
    "RB_MAILPIT_SMTP_PORT": "18512",
    "RB_MAILPIT_API_PORT": "18513",
    "RB_WORKLOAD_SEED": "20261209",
}


def ensure_env_file(path: Path = ENV_FILE) -> dict[str, str]:
    """Read the stack's settings, creating the file (with fresh secrets) on first use.

    The file is gitignored. The signing key is stored in it, so agent tokens survive a gateway
    restart; the Postgres password and the control token never appear in the repository.
    """
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text("utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                name, _, value = line.partition("=")
                values[name.strip()] = value.strip()
    wanted = {
        **DEFAULTS,
        "RB_PG_PASSWORD": secrets.token_urlsafe(18),
        "RB_CONTROL_TOKEN": secrets.token_urlsafe(24),
        "RB_SIGNING_KEY": base64.b64encode(os.urandom(32)).decode("ascii"),
    }
    changed = False
    for name, value in wanted.items():
        if name not in values:
            values[name], changed = value, True
    if changed or not path.exists():
        path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), "utf-8")
    return values


def run(
    command: list[str], *, check: bool = True, timeout: float = 600, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(
        command,
        cwd=REPO,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        input=stdin,
        check=False,
    )
    if check and done.returncode != 0:
        tail = ((done.stdout or "") + (done.stderr or ""))[-1500:]
        raise RuntimeError(f"{' '.join(command[:6])} failed ({done.returncode}): {tail}")
    return done


@dataclass
class Stack:
    env: dict[str, str] = field(default_factory=ensure_env_file)

    @property
    def prefix(self) -> str:
        return self.env["RB_CONTAINER_PREFIX"]

    @property
    def dsn(self) -> str:
        return (
            f"postgresql://rippleback:{self.env['RB_PG_PASSWORD']}"
            f"@127.0.0.1:{self.env['RB_PG_PORT']}/rippleback"
        )

    def compose(self, *args: str, check: bool = True, timeout: float = 1200) -> str:
        command = [
            "docker",
            "compose",
            "-p",
            PROJECT,
            "--env-file",
            str(ENV_FILE),
            "-f",
            "deploy/compose.yaml",
            "-f",
            "deploy/compose.hostports.yaml",
            *args,
        ]
        done = run(command, check=check, timeout=timeout)
        return done.stdout + done.stderr

    def container(self, name: str) -> str:
        return f"{self.prefix}-{name}"

    def exec(
        self, name: str, *command: str, check: bool = True, timeout: float = 120
    ) -> subprocess.CompletedProcess[str]:
        return run(["docker", "exec", self.container(name), *command], check=check, timeout=timeout)

    def mint(self, agent_id: str) -> str:
        done = self.exec(
            "gateway", "python", "-m", "rippleback.gateway.ctl", "token", agent_id, agent_id
        )
        return done.stdout.strip()

    def control(self, path: str) -> dict[str, Any]:
        done = self.exec("gateway", "python", "-m", "rippleback.gateway.ctl", "get", path)
        answer: dict[str, Any] = json.loads(done.stdout)
        return answer

    def wait_healthy(self, name: str, timeout: float = 120) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            done = run(
                ["docker", "inspect", "-f", "{{.State.Health.Status}}", self.container(name)],
                check=False,
            )
            if done.stdout.strip() == "healthy":
                return
            time.sleep(1)
        raise TimeoutError(f"{name} did not become healthy")


class Worker:
    """One `agents.worker run` process, started with `docker exec -i` inside an agent container."""

    def __init__(self, stack: Stack, role: str, token: str) -> None:
        self.role = role
        self.process = subprocess.Popen(
            [
                "docker",
                "exec",
                "-i",
                stack.container(f"agent-{role}"),
                "python",
                "-m",
                "agents.worker",
                "run",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=REPO,
        )
        self._send({"token": token})
        ready = self._read()
        if not ready.get("ok"):
            raise RuntimeError(f"{role} worker did not start: {ready}")

    def _send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def _read(self) -> dict[str, Any]:
        assert self.process.stdout is not None
        line = self.process.stdout.readline()
        if not line:
            error = self.process.stderr.read() if self.process.stderr else ""
            raise RuntimeError(f"{self.role} worker closed: {error[-800:]}")
        decoded: dict[str, Any] = json.loads(line)
        return decoded

    def task(self) -> dict[str, Any]:
        self._send({"op": "task"})
        return self._read()

    def stop(self) -> None:
        with contextlib.suppress(BrokenPipeError, OSError):
            self._send({"op": "stop"})
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
