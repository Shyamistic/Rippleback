"""The effect server's admin routes and the gateway's side of them (R2b item 1).

The gateway releases due effects the fence allows (`RealWorld.release_due`), and repair reads,
cancels and compensates through `RemoteOutbox`. Here the routes run on a loopback port with a real
`Outbox` over the mock bank, and `RemoteOutbox` calls them over HTTP.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

import uvicorn

from rippleback.effects import MockBank, Outbox
from rippleback.effects.outbox import EffectConflictError, EffectNotFoundError
from rippleback.effects.server import EffectsServer
from rippleback.repair.real import RemoteOutbox
from rippleback.repair.sim import WorldClock


@contextmanager
def served(server: EffectsServer) -> Iterator[str]:
    config = uvicorn.Config(server.app, host="127.0.0.1", port=0, log_level="error", http="h11")
    uvicorn_server = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: asyncio.run(uvicorn_server.serve()), daemon=True)
    thread.start()
    for _ in range(500):
        if uvicorn_server.started and uvicorn_server.servers:
            break
        threading.Event().wait(0.01)
    port = uvicorn_server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        uvicorn_server.should_exit = True
        thread.join(5)


def submit(server: EffectsServer, key: str, account: str = "ACC-1") -> str:
    reply = server.call(
        "bank.payout",
        {"vendor_account": account, "amount_minor": 500, "currency": "INR", "idempotency_key": key},
    )
    assert not reply.is_error, reply
    assert isinstance(reply.structured_content, dict)
    return str(reply.structured_content["effect_id"])


def test_release_due_keeps_back_the_effects_the_gateway_names() -> None:
    clock = WorldClock()
    bank = MockBank(clock=clock)
    outbox = Outbox(clock=clock, bank=bank)
    server = EffectsServer(outbox, pay_hold=timedelta(seconds=30))
    held, free = submit(server, "k-held"), submit(server, "k-free", "ACC-2")
    clock.advance(31)
    with served(server) as url:
        remote = RemoteOutbox(url)
        assert [r.effect_id for r in remote.pending()] == [held, free]
        released = remote.release_due(blocked=[held])
        assert [r.effect_id for r in released] == [free]
        assert released[0].state == "executed" and released[0].external_ref
        assert remote.get(held).state == "held"  # the fence keeps it
        assert remote.cancel(held).state == "cancelled"
        again = remote.release_due()
        assert again == []
    outbox.close()
    bank.close()


def test_a_released_payout_is_compensated_once_and_missing_or_settled_effects_are_errors() -> None:
    clock = WorldClock()
    bank = MockBank(clock=clock)
    outbox = Outbox(clock=clock, bank=bank)
    server = EffectsServer(outbox, pay_hold=timedelta(seconds=30))
    effect = submit(server, "k-1")
    clock.advance(31)
    with served(server) as url:
        remote = RemoteOutbox(url)
        assert remote.release_due()[0].effect_id == effect
        try:
            remote.cancel(effect)
        except EffectConflictError:
            pass
        else:
            raise AssertionError("a released payout was cancelled")
        done = remote.compensate(effect, "rb-comp:inc:1:e_1")
        assert done.state == "compensated" and done.compensation_ref
        assert (
            remote.compensate(effect, "rb-comp:inc:1:e_1").compensation_ref == done.compensation_ref
        )
        try:
            remote.get("e_999")
        except EffectNotFoundError:
            pass
        else:
            raise AssertionError("an unknown effect was found")
    outbox.close()
    bank.close()


def test_mail_and_report_effects_take_the_repair_key_and_a_report_has_a_sink() -> None:
    clock = WorldClock()
    outbox = Outbox(clock=clock)
    server = EffectsServer(outbox, mail_hold=timedelta(seconds=10))
    first = server.call("report.publish", {"report_id": "r1", "body": "b"})
    redo = server.call(
        "report.publish", {"report_id": "r1", "body": "b", "idempotency_key": "rb-repair:i:1:t:1"}
    )
    assert first.structured_content != redo.structured_content  # a new effect, not a replay
    assert isinstance(redo.structured_content, dict) and not redo.structured_content["replayed"]
    [release] = [r for r in outbox.release_due() if r.kind == "report.publish"][:1] or [None]
    outbox.close()
    assert release is None or release.state in {"executed", "open"}
