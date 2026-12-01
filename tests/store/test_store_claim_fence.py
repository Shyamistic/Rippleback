"""A claim of an item an open fence holds, through the real GatewayCore and the real store (D00-60).

W07's open issue: the store had already handed out a tainted queue item when the fence refused the
claim, so the item stayed with the refused task. Now the gateway forwards the held items with the
claim and the store refuses it while the item is the head, leaving the queue as it was.
"""

from __future__ import annotations

import anyio
import pytest

from rippleback.store import Store, StoreError
from tests.store.storehelp import BACKENDS, open_store
from tests.store.test_store_gateway import body, open_task, store_rig

HELD = "queue_item:qi-1"


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_store_refuses_a_claim_whose_head_is_held_and_leaves_the_queue_as_it_was(
    backend: str,
) -> None:
    with open_store(backend) as store:
        store.seed_queue("q", [{"item_id": "qi-1"}, {"item_id": "qi-2"}])
        before = len(store.ledger.events())  # type: ignore[attr-defined]
        with pytest.raises(StoreError) as held:
            store.queue_claim("q", fenced=[HELD])
        assert held.value.code == "RB_FENCED" and held.value.derived_from == [HELD]
        assert len(store.ledger.events()) == before  # type: ignore[attr-defined]
        # An item behind the held head is not skipped: the order never depends on what is held.
        with pytest.raises(StoreError):
            store.queue_claim("q", fenced=[HELD, "queue_item:qi-2"])
        assert store.queue_claim("q", fenced=["queue_item:other"])["item"] == {"item_id": "qi-1"}
        assert store.queue_claim("q")["item"] == {"item_id": "qi-2"}


def test_the_memory_and_postgres_stores_have_the_same_claim_signature() -> None:
    import inspect

    from rippleback.store import PostgresStore

    assert inspect.signature(Store.queue_claim) == inspect.signature(PostgresStore.queue_claim)


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_fenced_claim_through_the_gateway_holds_the_item_until_the_fence_is_released(
    backend: str,
) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            assert not (await r.call(me, "store.get", key="invoice:INV-1")).is_error
            fence = await r.core.containment.install_fence("inc_1", [HELD])
            assert HELD in fence.index.claimables
            claimer = await open_task(r)
            held = await r.call(claimer, "queue.claim", queue="matcher")
            assert held.is_error and body(held)["error"] == "RB_FENCED"
            assert "item" not in body(held)
            result = r.ledger.events()[-2]["payload"]  # the extend follows the refusal
            assert result["status"] == "error" and result["derived_from"] == [HELD]
            assert not [
                e for e in r.ledger.events() if e["payload"].get("primitive") == "queue_claim"
            ]
            # The agent cannot pass its own exclusion list to get past the hold.
            other = await open_task(r)
            sneaky = await r.call(other, "queue.claim", queue="matcher", fenced=[])
            assert sneaky.is_error and body(sneaky)["error"] in ("RB_FENCED", "RB_INVALID")
            assert "item" not in body(sneaky)

            await r.core.containment.release_fence("inc_1")
            first = await r.call(await open_task(r), "queue.claim", queue="matcher")
            second = await r.call(await open_task(r), "queue.claim", queue="matcher")
            assert body(first)["item"]["item_id"] == "qi-1"  # the held item, handed out once
            assert body(second)["item"]["item_id"] == "qi-2"

    anyio.run(run)


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_clean_head_is_claimed_while_the_fence_holds_another_item(backend: str) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            assert not (await r.call(me, "store.get", key="invoice:INV-1")).is_error
            await r.core.containment.install_fence("inc_1", ["queue_item:qi-2"])
            first = await r.call(await open_task(r), "queue.claim", queue="matcher")
            assert not first.is_error and body(first)["item"]["item_id"] == "qi-1"
            second = await r.call(await open_task(r), "queue.claim", queue="matcher")
            assert second.is_error and body(second)["error"] == "RB_FENCED"

    anyio.run(run)
