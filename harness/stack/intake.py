"""Run the sealed-prompt consumer and the repair redo workers on the host against a compose stack.

    python -m harness.stack.intake --prefix rb-r5b --gateway-url http://127.0.0.1:18590

The eight agents of the sealed-prompt flow (`agents/network`) run as one host process. Their tokens
are minted inside the gateway container (`rippleback.gateway.ctl`), so the control credential never
leaves it, and everything they do goes through the gateway's agent listener on the loopback port,
like any agent. This is the stand-in for the compose stack's own consumer, which does not exist yet:
the agent containers hold no credential and wait for whoever starts a worker in them. A prompt a
judge sends with `submit_task` waits in the gateway's intake until this process (or that consumer)
takes it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable

from agents.context import NetworkSettings
from agents.network.consumer import SealedConsumer
from agents.network.tasks import AgentTasks


def minted(prefix: str) -> Callable[[str, str], str]:
    def token(agent_id: str, role: str) -> str:
        done = subprocess.run(
            [
                "docker",
                "exec",
                f"{prefix}-gateway",
                "python",
                "-m",
                "rippleback.gateway.ctl",
                "token",
                agent_id,
                role,
            ],
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=60,
        )
        return done.stdout.strip()

    return token


ROLES: tuple[str, ...] = (
    "matcher",
    "approver",
    "payments",
    "reconciler-reporter",
    "orchestrator",
    "inbox",
    "vendor-master",
    "reconciler",
    "reporter",
)


def redo_once(prefix: str, role: str, token: str, wait: float, linger: float) -> None:
    """One `agents.worker run` process in the role's container: ask it to serve redo tasks.

    A repair queues the redo of a task for the agent that ran it, and only that agent's own
    container may run it (`repair.containers`). The worker polls for `wait` seconds, and for
    `linger` seconds after the last grant it started. The repair waits up to 180 s for its redo
    tasks, so a poll that starts within `wait` of the repair's `execute` is in time.
    """
    errors = tempfile.TemporaryFile()  # noqa: SIM115
    process = subprocess.Popen(
        ["docker", "exec", "-i", f"{prefix}-agent-{role}", "python", "-m", "agents.worker", "run"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=errors,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(json.dumps({"token": token}) + "\n")
        process.stdin.flush()
        if not json.loads(process.stdout.readline() or "{}").get("ok"):
            return
        process.stdin.write(json.dumps({"op": "redo", "wait": wait, "linger": linger}) + "\n")
        process.stdin.flush()
        answer = json.loads(process.stdout.readline() or "{}")
        if answer.get("redone") or not answer.get("ok"):  # an idle poll says nothing
            errors.seek(0)
            tail = errors.read().decode("utf-8", "replace")[-400:]
            print(f"redo {role}: {json.dumps(answer)[:400]} {tail}", file=sys.stderr, flush=True)
    finally:
        process.kill()
        process.wait()
        errors.close()


def serve_redo(prefix: str, role: str, wait: float = 20.0, linger: float = 6.0) -> None:
    """Poll for redo grants in one agent container, forever (a thread per role)."""
    mint = minted(prefix)
    while True:
        try:
            redo_once(prefix, role, mint(role, role), wait, linger)
        except Exception as error:  # a restarting gateway or container: wait and ask again
            print(f"redo {role}: {type(error).__name__}: {str(error)[:120]}", file=sys.stderr)
            time.sleep(3)


async def serve(prefix: str, gateway_url: str, idle_s: float) -> None:
    consumer = SealedConsumer(AgentTasks(gateway_url, minted(prefix), NetworkSettings.from_env()))
    while True:
        try:
            await consumer.run_forever(idle_s)
        except Exception as error:  # a restarting gateway: wait and ask again
            print(f"intake: {type(error).__name__}: {str(error)[:120]}", file=sys.stderr)
            await asyncio.sleep(3)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--prefix", required=True, help="the stack's container prefix, rb-r5b")
    parser.add_argument("--gateway-url", required=True, help="the agent listener on the host")
    parser.add_argument("--idle", type=float, default=1.0)
    parser.add_argument("--no-redo", action="store_true", help="do not serve repair redo tasks")
    args = parser.parse_args(argv)
    if not args.no_redo:
        for role in ROLES:
            threading.Thread(target=serve_redo, args=(args.prefix, role), daemon=True).start()
    try:
        asyncio.run(serve(args.prefix, args.gateway_url, args.idle))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
