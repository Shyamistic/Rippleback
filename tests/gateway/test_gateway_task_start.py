"""PolicyHook.start: the fence can refuse a task under a tainted configuration (tools.md
section 10, rule 1) before its task_start is appended."""

from __future__ import annotations

import anyio
import pytest
from gateway_support import CONTROL_TOKEN, Recorder, http_rig, rig

from rippleback.gateway.core import TaskRefused
from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.policy import Decision

FENCED = Decision.deny("config is tainted", code=ErrorCode.FENCED, derived_from=["config:cfg-1"])


def test_start_sees_the_task_under_the_commit_lock() -> None:
    hook = Recorder()

    async def run() -> None:
        async with rig(hook) as r:
            grant = await r.core.start_task("matcher-1", "matcher", parent_message="message:m-1")
            assert grant is not None
            [view] = hook.start_views
            assert view.task_id == grant.task_id and view.config_version == grant.config_version
            assert view.parent_message == "message:m-1"
            assert hook.lock_held_in_start == [True]

    anyio.run(run)


def test_a_refused_start_appends_nothing_and_opens_no_task() -> None:
    hook = Recorder()
    hook.start_decision = FENCED

    async def run() -> None:
        async with rig(hook) as r:
            with pytest.raises(TaskRefused) as info:
                await r.core.start_task("matcher-1", "matcher")
            assert info.value.code is ErrorCode.FENCED and info.value.http_status == 409
            assert r.kinds() == []
            assert r.core.tasks.counts() == {"open": 0, "total": 0}

    anyio.run(run)


def test_a_quarantine_at_start_suspends_the_agent() -> None:
    hook = Recorder()
    hook.start_decision = Decision.quarantine("hard signal")

    async def run() -> None:
        async with rig(hook) as r:
            with pytest.raises(TaskRefused) as info:
                await r.core.start_task("matcher-1", "matcher")
            assert info.value.code is ErrorCode.QUARANTINED and info.value.http_status == 403
            assert r.core.tokens.is_suspended("matcher-1")

    anyio.run(run)


def test_a_refused_intake_task_goes_back_to_the_queue() -> None:
    hook = Recorder()

    async def run() -> None:
        async with rig(hook) as r:
            sealed = r.core.submit_sealed_task("pay INV-1", sealed=True, idempotency_key=None)
            hook.start_decision = FENCED
            with pytest.raises(TaskRefused):
                await r.core.start_task("orchestrator-1", "orchestrator", intake=True)
            assert sealed.status == "queued" and sealed.claimed_by is None
            hook.start_decision = Decision()
            grant = await r.core.start_task("orchestrator-1", "orchestrator", intake=True)
            assert grant is not None and grant.task_id == sealed.task_id

    anyio.run(run)


def test_both_apis_answer_a_refused_start_with_the_code() -> None:
    async def run() -> None:
        async with http_rig() as r:
            hook = Recorder()
            hook.start_decision = FENCED
            r.gateway.core.policy = hook
            token = await r.agent_token()
            async with r.agent_client(token) as http:
                refused = await http.post("/agents/matcher-1/tasks", json={})
            assert refused.status_code == 409
            assert refused.json()["error"] == "RB_FENCED" and refused.json()["retryable"] is True
            async with r.control_client(CONTROL_TOKEN) as control:
                via_control = await control.post("/control/v1/agents/matcher-1/tasks", json={})
            assert via_control.status_code == 409 and via_control.json()["error"] == "RB_FENCED"
            assert r.of_kind("task_start") == []

    anyio.run(run)
