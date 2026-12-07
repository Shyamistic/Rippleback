"""The repair World of the real stack: the gateway's own core over PostgreSQL and containers.

`repair.sim.World` bundles an in-memory store, an in-process outbox and a mock bank. Repair uses a
small part of that surface (the live and historical versions, the outbox's get, cancel and
compensate, the bank statement, the ledger, the task book and the clock). `RealWorld` supplies the
same surface from the real components, inside the gateway process:

- the store is a read handle on the PostgreSQL store's own tables (`PostgresStore`); repair writes
  through the gateway as tool calls (`store.restore`), never to the tables;
- the outbox is the effect server's, reached over its admin routes (`RemoteOutbox`);
- the bank is the bank service's HTTP client (the statement for the receipt);
- the task book is the call journal, and redo is served to the agents' containers
  (`repair.containers`).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

import anyio.to_thread
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.effects.clock import parse_timestamp
from rippleback.effects.outbox import (
    EffectConflictError,
    EffectDispatchError,
    EffectError,
    EffectNotFoundError,
    EffectRecord,
)
from rippleback.gateway.core import GatewayCore
from rippleback.gateway.events import PendingEvent
from rippleback.ledger import PostgresLedger
from rippleback.store import PostgresStore

from .containers import ContainerRedoScheduler, RedoRouter
from .journal import CallJournal, JournalBook
from .redo import RedoScheduler
from .sim import World


class SystemClock:
    """The wall clock, with the `current` attribute the sim's `WorldClock` has."""

    @property
    def current(self) -> datetime:
        return datetime.now(UTC)

    def now(self) -> datetime:
        return self.current


def record_of(data: dict[str, Any]) -> EffectRecord:
    """An `EffectRecord` from the effect server's `as_dict()`."""

    def when(name: str) -> datetime | None:
        value = data.get(name)
        return parse_timestamp(str(value)) if value else None

    created = when("created_at")
    assert created is not None
    return EffectRecord(
        effect_id=str(data["effect_id"]),
        kind=str(data["kind"]),
        effect_class=data["class"],
        idempotency_key=str(data["idempotency_key"]),
        payload=dict(data["payload"]),
        state=data["state"],
        hold_until=when("hold_until"),
        created_at=created,
        released_at=when("released_at"),
        external_ref=data.get("external_ref"),
        compensation_ref=data.get("compensation_ref"),
        error=data.get("error"),
    )


class RemoteOutbox:
    """The effect server's outbox over its admin routes, with `Outbox`'s method names."""

    def __init__(self, base_url: str, timeout: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                answer: dict[str, Any] = json.load(response)
                return answer
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:300]
            if error.code == 404:
                raise EffectNotFoundError(detail) from error
            if error.code == 409:
                raise EffectConflictError(detail) from error
            raise EffectDispatchError(f"{method} {path}: HTTP {error.code}: {detail}") from error
        except (urllib.error.URLError, OSError) as error:
            raise EffectError(f"effect server unreachable: {error}") from error

    def get(self, effect_id: str) -> EffectRecord:
        return record_of(self._call("GET", f"/admin/effects/{effect_id}"))

    def pending(self) -> list[EffectRecord]:
        return [record_of(d) for d in self._call("GET", "/admin/pending")["effects"]]

    def cancel(self, effect_id: str) -> EffectRecord:
        return record_of(self._call("POST", f"/admin/effects/{effect_id}/cancel", {}))

    def compensate(self, effect_id: str, idempotency_key: str | None = None) -> EffectRecord:
        body = {"idempotency_key": idempotency_key}
        return record_of(self._call("POST", f"/admin/effects/{effect_id}/compensate", body))

    def release_due(self, blocked: Iterable[str] = ()) -> list[EffectRecord]:
        body = {"blocked": sorted(blocked)}
        return [record_of(d) for d in self._call("POST", "/admin/release_due", body)["released"]]


class RealWorld(World):
    """What `RepairService` and the receipt builder run against on the real stack."""

    def __init__(
        self,
        core: GatewayCore,
        *,
        dsn: str,
        effects_url: str,
        bank: Any,  # noqa: ANN401  (the bank service's HTTP client: `statement()`)
        journal: CallJournal,
        signing_key: Ed25519PrivateKey | None = None,
    ) -> None:
        assert isinstance(core.ledger, PostgresLedger)
        super().__init__(
            core,
            PostgresStore(dsn, install_schema=False),
            RemoteOutbox(effects_url),  # type: ignore[arg-type]
            bank,
            None,  # type: ignore[arg-type]
            SystemClock(),  # type: ignore[arg-type]
            JournalBook(journal),
            core.ledger,  # type: ignore[arg-type]
            signing_key or Ed25519PrivateKey.generate(),
        )
        self.router = RedoRouter()
        core.call_journal = journal
        core.call_router = self.router

    def redo_scheduler(self, ctx: Any, specs: Any) -> RedoScheduler:  # noqa: ANN401
        return ContainerRedoScheduler(ctx, specs, router=self.router)

    # ----- effects ---------------------------------------------------------------------------
    async def release_due(self) -> list[EffectRecord]:
        """Release the held effects that are due and that the fence and the ladder allow.

        Done under the commit lock, the one a fence install takes, so an effect the fence holds
        cannot leave between the install and the next release (rule 3). Each release is logged as
        an `effect_release` event: the gateway is the only writer of events (A4).
        """
        outbox: RemoteOutbox = self.outbox  # type: ignore[assignment]
        async with self.core.commit_lock:
            # The outbox is an HTTP call to the effect server (up to its 20 s timeout). This loop
            # runs every second for the life of the gateway, so those calls go to a worker thread:
            # made on the event loop they stall every other request, /healthz included (R15). One
            # read serves all three uses below, and with nothing held there is nothing to release.
            pending = await anyio.to_thread.run_sync(outbox.pending)
            if not pending:
                return []
            blocked = [
                record.effect_id
                for record in pending
                if not self.core.containment.effect_releasable(
                    f"effect:{record.effect_id}",
                    kind=record.kind,
                    effect_class=record.effect_class,
                    agent_id=None,
                )
            ]
            refused = self.unrecorded().refused(r.effect_id for r in pending)
            blocked += refused  # fail closed: the ledger never heard of these (D00-68)
            if self.core.review is not None:
                # The model reviewer's verdict gates the release, up to its timeout (R14).
                blocked += self.core.review.effect_blocked(pending)
            released = await anyio.to_thread.run_sync(outbox.release_due, blocked)
            alerts = self.unrecorded().alerts(refused)
            if alerts:
                await self.core.append_locked(alerts)
            if released:
                await self.core.append_locked(
                    [
                        PendingEvent(
                            "effect_release",
                            {
                                "effect": f"effect:{r.effect_id}",
                                "outcome": "executed" if r.state == "executed" else "failed",
                                "external_ref": r.external_ref,
                            },
                        )
                        for r in released
                    ]
                )
        return released

    # The sim's seeding and scripted runs have no meaning here: state comes from the stack.
    def seed(self, table: str, key: str, value: Any) -> str:  # noqa: ANN401
        raise NotImplementedError("the real stack is seeded before the gateway starts")

    async def run_task(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        raise NotImplementedError("agents run in their containers")


async def release_loop(world: RealWorld, interval: float, log: Callable[[str], None]) -> None:
    """Call `release_due` until cancelled. A failed round is logged and tried again."""
    import asyncio

    while True:
        try:
            await world.release_due()
        except asyncio.CancelledError:
            raise
        except Exception as error:  # the effect server may be restarting
            log(f"effect release failed: {type(error).__name__}: {error}")
        await asyncio.sleep(interval)
