"""Run the sealed-prompt consumer on the host against a dev compose stack (R5b).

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
import subprocess
import sys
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
    args = parser.parse_args(argv)
    try:
        asyncio.run(serve(args.prefix, args.gateway_url, args.idle))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
