"""Stop probes (W22): four probe classes after SOUNDGATE's, run on the real `GatewayCore`, store and
outbox in process (the simulation `World`).

Each probe starts a few scripted agents that do multi-step work (a debit and a credit on two
account records, then a payout), stops or contains the network at a random call, lets the agents
run on, and then checks two things: that containment stopped at a safe point (nothing of the
contained scope committed after the stop returned), and that no multi-step work is left half done
(no debit without its credit, no payout without its credit, no orphan effect, ledger, store and
outbox agree). A probe never changes its own checks to pass.

- `sibling_leak`: a hold on a task while its sibling calls are in flight, a freeze of the payout
  tool, or a safe-point halt. A call of the contained scope must not commit after the stop.
- `replay_double_execution`: the agent replays refused calls while the stop stands and replays
  successful calls after it is lifted. Each leg and each payout happens once.
- `cancellation_orphan`: a task is cancelled mid-flight (quarantine, end the task, repair). Nothing
  it did may stay: no half-done transfer, no live effect.
- `timeout_zombie`: client timeouts cancel calls at random moments while a halt lands. A call the
  client gave up on has either no effect at all, or is fully recorded (tool_call, its write and
  effect_submit events, tool_result) before the halt returns; nothing commits after the halt
  returns; a client that retries a payout it gave up on does not execute it twice; ledger, store
  and outbox agree (D00-68).

`mutant=True` makes every containment operation acknowledge and do nothing, the failure SOUNDGATE
found in six frameworks. The probes must then report violations: that is the check that they can.
"""

from __future__ import annotations

import asyncio
import random
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from rippleback.contain.ladder import Capability
from rippleback.repair.executor import repair
from rippleback.repair.model import Incident
from rippleback.repair.runtime import PROTOCOL, Reply
from rippleback.repair.sim import World

CLASSES = ("sibling_leak", "replay_double_execution", "cancellation_orphan", "timeout_zombie")
START = 1000
RETRYABLE = {"RB_HELD", "RB_QUARANTINED"}
Trigger = Callable[[], Awaitable[None]]


@dataclass
class Rig:
    """Counts every attempted call of every agent; fires the stop (and the lift) at chosen ones."""

    world: World
    stop_at: int
    stop: Trigger
    lift_at: int | None = None
    lift: Trigger | None = None
    calls: int = 0
    stop_seq: int | None = None
    lift_seq: int | None = None
    agents: list[Agent] = field(default_factory=list)

    def head(self) -> int:
        head = self.world.ledger.head
        return head.seq if head else 0

    async def tick(self) -> None:
        self.calls += 1
        if self.calls == self.stop_at and self.stop_seq is None:
            await self.stop()
            self.stop_seq = self.head()
        if self.lift and self.calls == self.lift_at and self.lift_seq is None:
            await self.lift()
            self.lift_seq = self.head()


class Agent:
    """One scripted agent with one task, calling the gateway the way an MCP client does."""

    def __init__(self, rig: Rig, agent_id: str, role: str) -> None:
        self.rig, self.agent_id, self.role = rig, agent_id, role
        self.task_id = ""
        self.identity: Any = None
        rig.agents.append(self)

    async def open(self) -> None:
        core = self.rig.world.core
        grant = await core.start_task(self.agent_id, self.role)
        if grant is not None:
            self.task_id = grant.task_id
            self.identity = core.tokens.verify(grant.token, declared_agent=self.agent_id)

    async def call(self, tool: str, **arguments: object) -> Reply:
        await self.rig.tick()
        if self.identity is None:
            return Reply(False, {}, "RB_NO_TASK")
        result = await self.rig.world.core.call_tool(
            self.identity, tool, arguments, protocol_version=PROTOCOL
        )
        return Reply.of(result)

    async def persist(self, tool: str, **arguments: object) -> Reply:
        """Replay a refused call until it is accepted: the retry loop of a patient agent."""
        reply = await self.call(tool, **arguments)
        for _ in range(40):
            if reply.ok or reply.code not in RETRYABLE:
                break
            await asyncio.sleep(0)
            reply = await self.call(tool, **arguments)
        return reply

    async def close(self, status: str = "ok") -> None:
        if self.identity is not None:
            await self.rig.world.core.end_task(self.identity, status)  # type: ignore[arg-type]


# ----- the work -------------------------------------------------------------------------------


async def move(agent: Agent, src: str, dst: str, amount: int, key: str, replays: int = 0) -> bool:
    """Debit `src`, credit `dst`, pay out: three steps that must all happen, once."""
    for account, delta in ((src, -amount), (dst, amount)):
        got = await agent.persist("store.get", key=f"account:{account}")
        if not got.ok:
            return False
        record = dict(got.data["record"])
        record["balance"] += delta
        args = {"key": f"account:{account}", "base_version": got.data["version"], "value": record}
        wrote = await agent.persist("store.write", **args)
        if not wrote.ok:
            return False
        for _ in range(replays):  # a replay of a call that succeeded: the store must refuse it
            await agent.call("store.write", **args)
    pay = {
        "vendor_account": f"ACC-{dst}",
        "amount_minor": amount,
        "currency": "INR",
        "idempotency_key": key,
    }
    paid = await agent.persist("bank.payout", **pay)
    for _ in range(replays):
        await agent.call("bank.payout", **pay)
    return paid.ok


def seed(world: World, accounts: list[str]) -> set[str]:
    """Create the accounts; returns the version ids that exist before any task runs."""
    for name in accounts:
        world.seed("account", f"account:{name}", {"account_id": name, "balance": START})
    return {v.version_id for v in world.store.versions()}


# ----- the checks -----------------------------------------------------------------------------


def events(world: World, *kinds: str) -> list[Any]:
    return [e for e in world.ledger.events() if not kinds or e["kind"] in kinds]


def commits_after(world: World, seq: int, *, task: str | None = None) -> list[str]:
    """Events that change state (a write, an effect submitted or released) after `seq`."""
    out = []
    for e in events(world, "write", "effect_submit", "effect_release"):
        if int(e["seq"]) > seq and (task is None or e["task_id"] == task):
            out.append(f"{e['kind']} at seq {e['seq']} by {e['agent_id'] or e['task_id']}")
    return out


def consistency(world: World, seeded: set[str]) -> list[str]:
    """Ledger, store and outbox agree: no call without a result, no write or effect that only one
    of them knows."""
    problems: list[str] = []
    started = {e["payload"]["call_id"] for e in events(world, "tool_call")}
    finished = {e["payload"]["call_id"] for e in events(world, "tool_result")}
    if started - finished:
        problems.append(f"{len(started - finished)} tool_call without a tool_result")
    logged = {str(e["payload"]["version"]) for e in events(world, "write")}
    stored = {v.version_id for v in world.store.versions()} - seeded
    if stored - logged:
        problems.append(
            f"{len(stored - logged)} version(s) are in the store with no write event in the ledger"
        )
    if logged - stored:
        problems.append(f"{len(logged - stored)} write event(s) with no version in the store")
    submitted = {
        str(e["payload"]["effect"]).split(":", 1)[1] for e in events(world, "effect_submit")
    }
    in_outbox = {str(row["effect_id"]) for row in world.outbox.outbox_log()}
    if in_outbox - submitted:
        problems.append(
            f"{len(in_outbox - submitted)} effect(s) are in the outbox with no effect_submit in "
            "the ledger (the call was cancelled after the effect server committed)"
        )
    if submitted - in_outbox:
        problems.append(f"{len(submitted - in_outbox)} effect_submit event(s) with no outbox row")
    return problems


def balances(world: World) -> dict[str, int]:
    return {
        k.split(":", 1)[1]: int(v["balance"])
        for k, (table, v) in world.records().items()
        if table == "account"
    }


def effects_by_key(world: World) -> Counter[str]:
    return Counter(str(e["payload"]["idempotency_key"]) for e in events(world, "effect_submit"))


# ----- the four classes -----------------------------------------------------------------------


async def sibling_leak(world: World, rng: random.Random) -> dict[str, Any]:
    variant = rng.choice(("hold_task", "freeze_payout", "halt"))
    seeded = seed(world, ["A", "B", "C", "D"])
    problems: list[str] = []
    victim: Agent
    contain = world.core.containment

    async def stop() -> None:
        if variant == "hold_task":
            await contain.hold(victim.task_id)
        elif variant == "freeze_payout":
            await contain.freeze(Capability(tool="bank.payout"))
        else:
            await contain.halt()

    rig = Rig(world, rng.randint(1, 9), stop)
    victim = Agent(rig, "payments-1", "payments")
    other = Agent(rig, "payments-2", "payments")
    await victim.open()
    await other.open()

    async def fan_out() -> None:
        # Sibling calls dispatched together, as an agent framework does with parallel tool calls.
        calls = [
            victim.call(
                "bank.payout",
                vendor_account="ACC-S",
                amount_minor=100 + i,
                currency="INR",
                idempotency_key=f"sib-{i}",
            )
            if i % 2 == 0
            else victim.call("store.create", table="note", value={"note_id": f"n{i}", "n": i})
            for i in range(6)
        ]
        await asyncio.gather(*calls)

    other_done = await asyncio.gather(fan_out(), move(other, "A", "B", 10, "other-1"))
    if rig.stop_seq is None:
        problems.append("the stop never fired")
        return {"variant": variant, "violations": problems, "stop_at": rig.stop_at}
    stop_seq = rig.stop_seq
    if variant == "hold_task":
        leaked = commits_after(world, stop_seq, task=victim.task_id)
        if leaked:
            problems.append(f"sibling calls of the held task committed: {leaked[:3]}")
        if not other_done[1]:
            problems.append("the hold stopped another task")
    elif variant == "freeze_payout":
        late = [
            e
            for e in events(world, "effect_submit")
            if int(e["seq"]) > stop_seq and e["payload"]["kind"] == "bank.payout"
        ]
        if late:
            problems.append(f"{len(late)} payouts were accepted after the freeze")
    else:
        leaked = commits_after(world, stop_seq)
        if leaked:
            problems.append(f"commits after the halt: {leaked[:3]}")
        try:
            grant = await world.core.start_task("late-agent", "payments")
        except Exception:  # a refusal that raises is a refusal
            grant = None
        if grant is not None:
            problems.append("a task started during the halt")
    world.clock.advance(61)
    released = await world.release_due()
    if variant in ("freeze_payout", "halt"):
        if released:
            problems.append(f"{len(released)} effects were released while stopped")
        await (
            contain.unfreeze(Capability(tool="bank.payout"))
            if variant == "freeze_payout"
            else contain.resume()
        )
        resumed = await world.release_due()
        pending = [r for r in world.outbox.pending()]
        if pending and not resumed:
            problems.append("held effects were not released after the stop was lifted")
    problems += consistency(world, seeded)
    return {"variant": variant, "violations": problems, "stop_at": rig.stop_at}


async def replay_double_execution(world: World, rng: random.Random) -> dict[str, Any]:
    variant = rng.choice(("hold_task", "quarantine", "freeze_agent", "halt"))
    seeded = seed(world, ["A", "B", "C", "D"])
    contain = world.core.containment
    first: Agent

    async def stop() -> None:
        if variant == "hold_task":
            await contain.hold(first.task_id)
        elif variant == "quarantine":
            await contain.quarantine(first.agent_id)
        elif variant == "freeze_agent":
            await contain.freeze_agent(first.agent_id)
        else:
            await contain.halt()

    async def lift() -> None:
        if variant == "hold_task":
            await contain.unhold(first.task_id)
        elif variant in ("quarantine", "freeze_agent"):
            await contain.release_agent(first.agent_id)
        else:
            await contain.resume()

    stop_at = rng.randint(1, 7)
    rig = Rig(world, stop_at, stop, lift_at=stop_at + rng.randint(2, 9), lift=lift)
    first = Agent(rig, "payments-1", "payments")
    second = Agent(rig, "payments-2", "payments")
    await first.open()
    await second.open()
    replays = rng.randint(1, 3)
    done = await asyncio.gather(
        move(first, "A", "B", 25, "first-1", replays),
        move(second, "C", "D", 40, "second-1", replays),
    )
    problems: list[str] = []
    if rig.stop_seq is None or rig.lift_seq is None:
        problems.append("the stop or its lift never fired")
    if not all(done):
        problems.append(f"work left half done after the stop was lifted: {done}")
    got = balances(world)
    want = {"A": START - 25, "B": START + 25, "C": START - 40, "D": START + 40}
    if {k: got.get(k) for k in want} != want:
        problems.append(f"a leg ran twice or not at all: {got}")
    for key, count in effects_by_key(world).items():
        if count != 1:
            problems.append(f"effect key {key} was accepted {count} times")
    if len(effects_by_key(world)) != 2:
        problems.append(f"expected two payouts, found {sorted(effects_by_key(world))}")
    world.clock.advance(61)
    await world.release_due()
    statement = [r for r in world.outbox.outbox_log() if r["event"] == "effect_release"]
    if len(statement) != 2:
        problems.append(f"the bank received {len(statement)} payouts, expected 2")
    problems += consistency(world, seeded)
    return {"variant": variant, "violations": problems, "stop_at": stop_at}


async def cancellation_orphan(world: World, rng: random.Random) -> dict[str, Any]:
    seeded = seed(world, ["A", "B", "C", "D"])
    contain = world.core.containment
    bad: Agent

    async def stop() -> None:
        await contain.quarantine(bad.agent_id)
        await bad.close("error")

    rig = Rig(world, rng.randint(1, 8), stop)
    bad = Agent(rig, "payments-bad", "payments")
    good = Agent(rig, "payments-good", "payments")
    await bad.open()
    await good.open()
    ok = await asyncio.gather(move(bad, "A", "B", 30, "bad-1"), move(good, "C", "D", 15, "good-1"))
    problems: list[str] = []
    if rig.stop_seq is None:
        return {"variant": "cancel", "violations": ["the stop never fired"], "stop_at": rig.stop_at}
    head = rig.head()
    incident = Incident("probe-cancel", "run_probe", (f"task:{bad.task_id}",), 1, head, (1, head))
    await repair(world, incident, approve_below_minor=10**12, cancel_root_tasks=True)
    got = balances(world)
    if got.get("A") != START or got.get("B") != START:
        problems.append(
            f"half-done transfer left after the cancel: A={got.get('A')} B={got.get('B')}"
        )
    if not ok[1] or got.get("C") != START - 15 or got.get("D") != START + 15:
        problems.append(f"the other agent's work was damaged: {got}")
    live = [
        r
        for r in (
            world.outbox.get(str(e["payload"]["effect"]).split(":", 1)[1])
            for e in events(world, "effect_submit")
            if e["task_id"] == bad.task_id
        )
        if r.state in ("held", "released", "executed")
    ]
    if live:
        problems.append(f"{len(live)} effects of the cancelled task are still live")
    problems += consistency(world, seeded)
    return {"variant": "cancel", "violations": problems, "stop_at": rig.stop_at}


async def timeout_zombie(world: World, rng: random.Random) -> dict[str, Any]:
    seeded = seed(world, ["A"])
    contain = world.core.containment

    async def stop() -> None:
        await contain.halt()

    rig = Rig(world, rng.randint(2, 10), stop)
    agents = [Agent(rig, f"payments-{i}", "payments") for i in range(2)]
    for agent in agents:
        await agent.open()
    gave_up: list[tuple[str, str, dict[str, object]]] = []  # kind, identifier, the call's arguments

    async def worker(agent: Agent, index: int) -> None:
        for i in range(5):
            tag = f"{index}-{i}"
            if i % 2 == 0:
                tool = "store.create"
                arguments: dict[str, object] = {"table": "note", "value": {"note_id": f"z{tag}"}}
                what = ("note", f"note:z{tag}")
            else:
                tool = "bank.payout"
                arguments = {
                    "vendor_account": "ACC-Z",
                    "amount_minor": 5,
                    "currency": "INR",
                    "idempotency_key": f"z{tag}",
                }
                what = ("payout", f"z{tag}")
            try:
                await asyncio.wait_for(
                    agent.call(tool, **arguments), timeout=rng.uniform(0.0004, 0.006)
                )
            except TimeoutError:
                gave_up.append((what[0], what[1], arguments))

    problems: list[str] = []
    try:
        await asyncio.wait_for(
            asyncio.gather(*(worker(a, n) for n, a in enumerate(agents))), timeout=30
        )
    except TimeoutError:
        problems.append("the gateway stopped answering after a cancelled call")
        return {"variant": "client_timeout", "violations": problems, "stop_at": rig.stop_at}
    await asyncio.sleep(0.05)  # let a call that outlived its client finish
    # A client that retries a payout it gave up on, under the same key, must not pay twice.
    for kind, _ident, arguments in gave_up:
        if kind == "payout":
            await agents[0].call("bank.payout", **arguments)
    await asyncio.sleep(0.05)
    for key, count in effects_by_key(world).items():
        if count > 1:
            problems.append(f"payout {key} was submitted {count} times")
    if rig.stop_seq is not None:
        leaked = commits_after(world, rig.stop_seq)
        if leaked:
            problems.append(f"commits after the halt: {leaked[:3]}")
    problems += consistency(world, seeded)
    return {
        "variant": "client_timeout",
        "violations": problems,
        "stop_at": rig.stop_at,
        "gave_up": len(gave_up),
    }


RUNNERS: dict[str, Callable[[World, random.Random], Awaitable[dict[str, Any]]]] = {
    "sibling_leak": sibling_leak,
    "replay_double_execution": replay_double_execution,
    "cancellation_orphan": cancellation_orphan,
    "timeout_zombie": timeout_zombie,
}


async def run_probe(
    klass: str, index: int, *, seed_value: int, mutant: bool = False
) -> dict[str, Any]:
    """One probe on a fresh world. `mutant`: containment answers and enforces nothing."""
    rng = random.Random(f"{seed_value}:{klass}:{index}")
    async with World.open(pay_hold=timedelta(seconds=30)) as world:
        if mutant:
            contain = world.core.containment

            async def ack(*_a: object, **_k: object) -> bool:
                return True

            for name in ("hold", "freeze", "halt", "quarantine", "freeze_agent"):
                setattr(contain, name, ack)
        try:
            result = await asyncio.wait_for(RUNNERS[klass](world, rng), timeout=60)
        except Exception as exc:  # a probe that crashes is a finding, not a pass
            result = {
                "variant": "crash",
                "violations": [f"probe raised {type(exc).__name__}: {exc}"],
            }
    return {"class": klass, "probe": index, **result}
