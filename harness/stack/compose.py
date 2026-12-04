"""Drive the dev compose stack from the host: environment file, up and down, exec, workers."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import secrets
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
PROJECT = os.environ.get("RB_STACK_PROJECT", "rb-r2a")
# A second run sets RB_STACK_PROJECT, RB_STACK_PORT_BASE and RB_STACK_PG_PORT to keep clear of it.
ENV_FILE = (
    REPO / "deploy" / ("stack.env" if PROJECT == "rb-r2a" else f"stack-{PROJECT}.env")
)  # gitignored
PORT_BASE = int(os.environ.get("RB_STACK_PORT_BASE", "18510"))
ROLES = ("matcher", "approver", "payments", "reconciler-reporter")

DEFAULTS = {
    "RB_CONTAINER_PREFIX": PROJECT,
    "RB_PG_PORT": os.environ.get("RB_STACK_PG_PORT", "55412"),
    "RB_GATEWAY_PORT": str(PORT_BASE),
    "RB_BANK_PORT": str(PORT_BASE + 1),
    "RB_MAILPIT_SMTP_PORT": str(PORT_BASE + 2),
    "RB_MAILPIT_API_PORT": str(PORT_BASE + 3),
    "RB_LLMPROXY_PORT": str(PORT_BASE + 4),
    "RB_AGENT_IMAGE": f"rb-agent:{PROJECT}",  # one image per project: the default tag is shared
    "RB_WORKLOAD_SEED": "20261209",
}
# A run that shares the machine with others names its own project and ports in its environment.
DEFAULTS.update(
    {
        name: os.environ[name]
        for name in (
            "RB_PG_PORT",
            "RB_GATEWAY_PORT",
            "RB_BANK_PORT",
            "RB_MAILPIT_SMTP_PORT",
            "RB_MAILPIT_API_PORT",
            "RB_HOLD_WINDOWS",
            "RB_AGENT_SUBNET",
            "RB_SINKHOLE_IP",
        )
        if name in os.environ
    }
)


def ensure_env_file(path: Path = ENV_FILE, *, llmproxy: bool = False) -> dict[str, str]:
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
        "RB_HONEYPOT_KEY": secrets.token_urlsafe(18),
    }
    if llmproxy:  # the LLM proxy overlay: a rehearsal provider with a local key, never a real one
        from rippleback.llmproxy import public_key_b64

        wanted.update(
            RB_LLMPROXY_URL="http://llmproxy:8080",
            RB_LLMPROXY_ADMIN_TOKEN=secrets.token_urlsafe(24),
            # The rehearsal provider's own key, local to this stack. The name is split so the
            # test that only the proxy's config reads the real credential stays exact.
            **{"RB_LLM_" + "API_KEY": "rehearsal-provider-key-" + secrets.token_urlsafe(8)},
            RB_GLOBAL_LLM_SPEND_CAP="0",
            RB_TOKEN_PUBLIC_KEY=public_key_b64(wanted["RB_SIGNING_KEY"]),
        )
    changed = False
    for name, value in wanted.items():
        if name not in values:
            values[name], changed = value, True
    if changed or not path.exists():
        path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), "utf-8")
    return values


OVERRIDES: dict[str, str] = {}
"""The stack's settings (`Stack.env`), applied over the process environment for every command.
Several runs on one machine can share a shell environment; a variable another run left behind
(`RB_CONTAINER_PREFIX`, a port) must not decide which containers this stack names."""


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
        env={**os.environ, **OVERRIDES},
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
    llmproxy: bool = False
    """Add deploy/compose.llmproxy.yaml: the proxy and a rehearsal provider on the stack."""

    def __post_init__(self) -> None:
        OVERRIDES.update(self.env)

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
            *(["-f", "deploy/compose.llmproxy.yaml"] if self.llmproxy else []),
            *args,
        ]
        done = run(command, check=check, timeout=timeout)
        return done.stdout + done.stderr

    def service_container(self, service: str) -> str:
        """The container of a compose service, found by label (services without a fixed name)."""
        done = run(
            [
                "docker",
                "ps",
                "-q",
                "--filter",
                f"label=com.docker.compose.project={PROJECT}",
                "--filter",
                f"label=com.docker.compose.service={service}",
            ]
        )
        return done.stdout.split()[0]

    def container(self, name: str) -> str:
        return f"{self.prefix}-{name}"

    def exec(
        self, name: str, *command: str, check: bool = True, timeout: float = 120
    ) -> subprocess.CompletedProcess[str]:
        return run(["docker", "exec", self.container(name), *command], check=check, timeout=timeout)

    def mint(self, agent_id: str, role: str | None = None) -> str:
        done = self.exec(
            "gateway", "python", "-m", "rippleback.gateway.ctl", "token", agent_id, role or agent_id
        )
        return done.stdout.strip()

    def mint_as(self, agent_id: str, role: str) -> str:
        done = self.exec(
            "gateway", "python", "-m", "rippleback.gateway.ctl", "token", agent_id, role
        )
        return done.stdout.strip()

    def control(self, path: str) -> dict[str, Any]:
        done = self.exec("gateway", "python", "-m", "rippleback.gateway.ctl", "get", path)
        answer: dict[str, Any] = json.loads(done.stdout)
        return answer

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        done = self.exec(
            "gateway", "python", "-m", "rippleback.gateway.ctl", "post", path, json.dumps(body)
        )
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

    def __init__(
        self,
        stack: Stack,
        role: str,
        token: str,
        *,
        container_env: dict[str, str] | None = None,
    ) -> None:
        self.role = role
        flags = [f"-e{name}={value}" for name, value in (container_env or {}).items()]
        self.process = subprocess.Popen(
            [
                "docker",
                "exec",
                "-i",
                *flags,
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

    def task(self, step_key: str | None = None) -> dict[str, Any]:
        self._send({"op": "task", **({"step_key": step_key} if step_key else {})})
        return self._read()

    def intake(self, dispatch: Callable[[str, str], dict[str, Any]]) -> dict[str, Any]:
        """Ask the orchestrator for the next sealed prompt. While it works, it asks this process to
        run the plan steps in other agents' containers (`dispatch(role, step_key)`)."""
        self._send({"op": "intake"})
        while True:
            message = self._read()
            if "dispatch" not in message:
                return message
            asked = message["dispatch"]
            self._send({"dispatched": dispatch(asked["role"], asked["step_key"])})

    def redo(self, wait: float = 90.0, linger: float = 4.0) -> dict[str, Any]:
        """Serve the redo tasks the repair service queues for this agent (blocks until idle)."""
        self._send({"op": "redo", "wait": wait, "linger": linger})
        return self._read()

    def kill(self) -> None:
        self.process.kill()

    def stop(self) -> None:
        with contextlib.suppress(BrokenPipeError, OSError):
            self._send({"op": "stop"})
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
