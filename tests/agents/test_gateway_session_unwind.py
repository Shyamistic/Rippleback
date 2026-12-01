"""GatewaySession.__aenter__ unwinds its exit stack when opening fails (R2a, W29 workaround)."""

from __future__ import annotations

import asyncio

import anyio
import pytest

from agents.runtime.client import GatewayConnection, GatewaySession


def test_the_container_entry_point_imports_in_a_fresh_interpreter() -> None:
    """`python -m agents.worker` is the first import in the agent container."""
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-c", "import agents.worker"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr[-600:]


def test_a_failed_open_leaves_nothing_entered() -> None:
    async def run() -> None:
        session = GatewaySession(GatewayConnection("http://127.0.0.1:1/mcp", "token"))
        with pytest.raises(BaseException):  # noqa: B017 - the transport's own error type varies
            await asyncio.wait_for(session.__aenter__(), timeout=5)
        # No callback is left on the stack, so nothing waits for an `__aexit__` that never comes.
        assert not session._stack._exit_callbacks
        # The next task group in this task starts and ends normally (anyio would raise here
        # about a cancel scope that is not the current one if the transport were still entered).
        async with anyio.create_task_group() as group:
            group.start_soon(anyio.sleep, 0)

    asyncio.run(run())


def test_a_cancelled_open_leaves_nothing_entered() -> None:
    async def run() -> None:
        session = GatewaySession(GatewayConnection("http://10.255.255.1:81/mcp", "token"))
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(session.__aenter__(), timeout=0.3)
        assert not session._stack._exit_callbacks
        async with anyio.create_task_group() as group:
            group.start_soon(anyio.sleep, 0)

    asyncio.run(run())
