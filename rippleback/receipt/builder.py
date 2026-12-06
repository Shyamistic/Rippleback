"""Build the signed receipt and the export bundle of one repaired incident (plan section 3.10).

Everything in the receipt is derived from the ledger and the store after the repair, not from what
the executor remembers, so a receipt can be rebuilt later and is the same. The closure is
recomputed over the events below the repair epoch (the contract's check 3), the clean and repaired
Merkle sets are partitioned by record key (D00-53), every damage-set member is accounted for exactly
once (bundle.md section 7.1), and effect covering points and the stopwatch come from fence and alert
events (D00-28, D00-48).
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.closure import (
    DamageSet,
    InMemoryLedgerView,
    VersionMeta,
    closure,
    parse_event,
)
from rippleback.gateway.events import PendingEvent
from rippleback.repair.model import Incident
from rippleback.repair.planner import (
    CANNOT_RERUN,
    EXTERNAL_DEPENDENT,
    EXTERNAL_DEPENDENT_WHY,
    NOT_REDONE,
)
from rippleback.repair.sim import World

from .crypto import LocalWitness, jcs, merkle_root, public_key_b64, sha256_jcs, sign_receipt
from .invariants import evaluate
from .twin import TwinState

Event = Mapping[str, Any]
BANK_KIND = {"payment": "payout", "refund": "refund", "transfer": "transfer"}
CONTRACTS = {
    "events": "contracts/events.schema.json@2",
    "receipt": "contracts/receipt.schema.json@2",
    "closure": "contracts/closure_spec.md@2",
}
CHANNELS = [
    {
        "channel": "human copy of a report into a spreadsheet",
        "component": "operator",
        "observed": False,
        "assumption": "A1",
        "note": "Out of scope by construction. Listed so a reader can judge the boundary.",
    }
]
IMPLICIT_CHANNELS = (
    (
        "external_app.model_calls",
        "A1",
        "The application calls its own model provider; the gateway does not see those calls.",
    ),
    (
        "external_app.internal_state",
        "A2",
        "The application keeps state between its own steps that is not a gateway record.",
    ),
)
NOT_REDONE_NOTE = (
    "not redone: Rippleback cannot re-run an external application's logic; its tainted records "
    "and effects are restored or compensated, and the owner must re-run this task"
)


def finance_invariants() -> list[dict[str, Any]]:
    """The five finance invariants the G1 workload exports (contracts/fixtures/invariants)."""
    path = (
        Path(__file__).resolve().parents[2]
        / "contracts/fixtures/invariants/invariants_finance.json"
    )
    return list(json.loads(path.read_text("utf-8"))["invariants"])


@dataclass(slots=True)
class Bundle:
    """The receipt and every file of the bundle, ready to write."""

    receipt: dict[str, Any]
    files: dict[str, bytes]
    public_key: str
    witness_public_key: str
    incident_id: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def write(self, path: Path) -> Path:
        """Write bundle.zip: `bundle.json` first, then every file in sorted order."""
        manifest = []
        for name in sorted(self.files):
            entry: dict[str, Any] = {
                "path": name,
                "sha256": hashlib.sha256(self.files[name]).hexdigest(),
            }
            if name.endswith(".jsonl"):
                entry["lines"] = len(self.files[name].splitlines())
            manifest.append(entry)
        meta = {**self.metadata, "files": manifest}
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("bundle.json", _json(meta))
            for name in sorted(self.files):
                archive.writestr(name, self.files[name])
        return path


def _json(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _jsonl(rows: Sequence[object]) -> bytes:
    return b"".join(jcs(row) + b"\n" for row in rows)


def _seconds(later: object, earlier: object) -> float:
    def parse(ts: str) -> datetime:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(UTC)

    return max(0.0, (parse(str(later)) - parse(str(earlier))).total_seconds())


def _point(event: Event) -> dict[str, Any]:
    return {"seq": event["seq"], "ts": event["ts"]}


WINDOW_SPAN = 256
EFFECT_REFS = ("effect_release", "effect_compensate")


def _mentions(event: Event, ref: str) -> bool:
    return ref in json.dumps(event["payload"], default=str)


def _anchor(events: Sequence[Event], roots: Sequence[str]) -> int | None:
    """The seq of the earliest event of `events` that belongs to a root, or None when a root has
    no event among them."""
    found: list[int] = []
    for ref in roots:
        kind, _, name = ref.partition(":")
        seqs = [
            int(e["seq"])
            for e in events
            if (kind == "task" and e["task_id"] == name)
            or (kind == "version" and e["kind"] == "write" and e["payload"].get("version") == ref)
            or (kind not in ("task", "version") and _mentions(e, ref))
        ]
        if not seqs:
            return None
        found.append(min(seqs))
    return min(found) if found else None


def window_done(roots: Sequence[str]) -> Callable[[Sequence[Event]], bool]:
    """Whether the events hold everything the incident's view needs (D00-74): an event of every
    root, the `task_start` of every task that has an event from the first root event on, and the
    `effect_submit` of every effect released or compensated from then on. Nothing older can be
    tainted, because a read never sees a version written later (D00-56)."""

    def done(events: Sequence[Event]) -> bool:
        anchor = _anchor(events, roots)
        if anchor is None:
            return False
        started = {e["task_id"] for e in events if e["kind"] == "task_start"}
        submitted = {e["payload"].get("effect") for e in events if e["kind"] == "effect_submit"}
        for e in events:
            if int(e["seq"]) < anchor:
                continue
            if e["task_id"] and e["task_id"] not in started:
                return False
            if e["kind"] in EFFECT_REFS and e["payload"].get("effect") not in submitted:
                return False
        return True

    return done


def read_back(
    world: World,
    head_seq: int,
    events: Sequence[Event],
    done: Callable[[Sequence[Event]], bool],
) -> tuple[Event, ...]:
    """The ledger from its head backwards, in steps that grow fourfold, until `done(events)`.
    The cost follows how far back the incident reaches, not how long the ledger is."""
    got = tuple(events)
    span = WINDOW_SPAN
    while not done(got):
        first = int(got[0]["seq"]) if got else head_seq + 1
        if first <= 1:
            break
        got = tuple(world.ledger.events(max(1, first - span), first - 1)) + got
        span *= 4
    return got


def _mode(world: World) -> str:
    """`docker` for a receipt built on the real stack's world, `sim` for the simulation's."""
    return "docker" if type(world).__name__ == "RealWorld" else "sim"


def _onset(events: Sequence[Event], incident: Incident) -> Event:
    """The fault's first write: the first write of the task that holds the first root event (or
    that event itself), never the first event of the ledger. An onset the incident names stands
    when it lies inside the view and not before the first root event."""
    first = _anchor(events, incident.roots)
    if first is None:
        return events[0]
    if incident.onset_seq > first:
        named = next((e for e in events if int(e["seq"]) == incident.onset_seq), None)
        if named is not None:
            return named
    start = next(e for e in events if int(e["seq"]) == first)
    task = start["task_id"]
    write = next(
        (
            e
            for e in events
            if int(e["seq"]) >= first and e["kind"] == "write" and task and e["task_id"] == task
        ),
        None,
    )
    return write or start


def _instant(text: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)


@dataclass(slots=True)
class _Version:
    version_id: str
    key: str
    table: str
    value: dict[str, Any] | None
    previous: str | None
    order: int
    writer_seq: int | None
    epoch: int
    task_id: str | None
    op: str
    has_restored_from: bool
    restored_from: str | None


class _Facts:
    """The log and the store, indexed once for one receipt."""

    def __init__(self, world: World, incident_id: str, events: Sequence[Event]) -> None:
        self.events: list[Event] = list(events)
        self.incident_id = incident_id
        self.steps: list[Event] = [
            e
            for e in self.events
            if e["kind"] == "repair_step" and e["payload"]["incident_id"] == incident_id
        ]
        writes = {e["payload"]["version"]: e for e in self.events if e["kind"] == "write"}
        self.versions: list[_Version] = []
        for index, v in enumerate(sorted(world.store.versions(), key=lambda x: x.seq)):
            w = writes.get(v.version_id)
            payload = w["payload"] if w else {}
            self.versions.append(
                _Version(
                    v.version_id,
                    v.key,
                    v.table,
                    v.value,
                    v.previous,
                    index,
                    int(w["seq"]) if w else None,
                    int(w.get("epoch", 0)) if w else 0,
                    w["task_id"] if w else None,
                    str(payload.get("op", "create")),
                    "restored_from" in payload,
                    payload.get("restored_from"),
                )
            )
        self.by_id = {v.version_id: v for v in self.versions}
        self.by_key: dict[str, list[_Version]] = {}
        for each in self.versions:
            self.by_key.setdefault(each.key, []).append(each)
        self.redo_tasks = {
            e["task_id"]: e["payload"]["redo_of"]
            for e in self.events
            if e["kind"] == "task_start" and e["payload"].get("redo_of")
        }
        self.submits = {
            e["payload"]["effect"]: e for e in self.events if e["kind"] == "effect_submit"
        }
        self.releases = {
            e["payload"]["effect"]: e
            for e in self.events
            if e["kind"] == "effect_release" and e["payload"]["outcome"] == "executed"
        }
        self.compensations = {
            e["payload"]["effect"]: e for e in self.events if e["kind"] == "effect_compensate"
        }
        self.fences = [
            e
            for e in self.events
            if e["kind"] == "fence"
            and e["payload"]["incident_id"] == incident_id
            and e["payload"]["operation"] in ("install", "extend")
        ]

    def step(self, kind: str, target: str) -> Event | None:
        """The last logged `repair_step` of the kind for the target."""
        found = [
            e
            for e in self.steps
            if e["payload"]["step"] == kind and e["payload"]["target"] == target
        ]
        return found[-1] if found else None

    def version_table(self) -> list[VersionMeta]:
        """The closure's version table (D00-40) from the store, with writers found in the view."""
        return [
            VersionMeta(
                v.version_id,
                v.key,
                v.table,
                "delete" if v.value is None else "create" if v.previous is None else "update",
                v.writer_seq,
            )
            for v in self.versions
        ]

    def keys_of(self, table_prefix: str | None = None) -> list[str]:
        return sorted({v.key for v in self.versions})

    def live(self, key: str, upto_seq: int | None = None) -> _Version | None:
        chosen: _Version | None = None
        for v in self.by_key.get(key, ()):
            if upto_seq is not None and v.writer_seq is not None and v.writer_seq > upto_seq:
                continue
            chosen = v
        return chosen


def _leaf(v: _Version) -> dict[str, str]:
    return {"record_key": v.key, "version_id": v.version_id, "value_hash": sha256_jcs(v.value)}


async def finish(world: World, incident: Incident, epoch: int) -> Event:
    """Append the closing `verify` step unless it already is the last step of the incident."""
    head = world.ledger.head
    mine: Callable[[Sequence[Event]], bool] = lambda found: any(  # noqa: E731
        e["kind"] == "repair_step" and e["payload"]["incident_id"] == incident.incident_id
        for e in found
    )
    events = read_back(world, head.seq if head else 0, (), mine)
    steps = [
        e
        for e in events
        if e["kind"] == "repair_step" and e["payload"]["incident_id"] == incident.incident_id
    ]
    if steps and steps[-1]["payload"]["step"] == "verify":
        return steps[-1]
    async with world.core.commit_lock:
        [ref] = await world.core.append_locked(
            [
                PendingEvent(
                    "repair_step",
                    {
                        "incident_id": incident.incident_id,
                        "step": "verify",
                        "target": incident.roots[0],
                        "result": "done",
                        "detail": "receipt built; clean-set roots compared; invariants evaluated",
                        "approved_by": None,
                    },
                    epoch=epoch,
                )
            ]
        )
    return world.ledger.events(ref.seq, ref.seq)[0]


async def build_bundle(
    world: World,
    incident: Incident,
    *,
    epoch: int,
    signing_key: Ed25519PrivateKey,
    witness: LocalWitness,
    invariants: Sequence[Mapping[str, Any]] | None = None,
    twin: TwinState | None = None,
) -> Bundle:
    """The signed receipt and the bundle files for the incident repaired in `epoch`."""
    verify = await finish(world, incident, epoch)
    head = world.ledger.head
    assert head is not None
    # The view is the part of the ledger the incident reaches into (D00-74), not all of it.
    events = read_back(world, head.seq, (), window_done(incident.roots))
    facts = _Facts(world, incident.incident_id, events)
    extend = {e["payload"]["target"]: e for e in facts.steps if e["payload"]["step"] == "extend"}
    roots = [*incident.roots, *sorted(extend)]
    if extend:
        events = read_back(world, head.seq, events, window_done(roots))
        facts = _Facts(world, incident.incident_id, events)
    view = InMemoryLedgerView(
        [parse_event(e) for e in events], versions=facts.version_table(), below_epoch=epoch
    )
    damage = closure(roots, view)
    members = [m.to_json() for m in damage]
    alert = _alert(facts, roots)
    install = next(e for e in facts.fences if e["payload"]["operation"] == "install")
    cutoff = int(install["payload"]["cutoff_seq"])
    sets = _merkle_sets(world, facts, damage, view, cutoff)
    restored, restored_open = _restored(facts, damage, view)
    effects, effect_open = _effects(facts, damage, epoch, install)
    tasks, task_open = _tasks(facts, damage, view, epoch)
    open_items = _open_items(facts, damage, restored_open + effect_open + task_open, epoch)
    rows = _rows(facts)
    results = [
        {
            "id": d["id"],
            "description": d.get("description", ""),
            "result": "pass" if evaluate(d, rows) else "fail",
        }
        for d in (invariants if invariants is not None else finance_invariants())
    ]
    all_events = events
    rounds = max((int(e["payload"]["round"]) for e in extend.values()), default=0)
    onset = _onset(all_events, incident)
    identified = alert or install
    repaired = [e for e in facts.steps if e["seq"] < verify["seq"]][-1:] or [verify]
    channels = [*CHANNELS, *_implicit_channels(all_events)]
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "incident_id": incident.incident_id,
        "generated_at": verify["ts"],
        "gateway_id": world.core.gateway_id,
        "run_id": incident.run_id,
        "mode": _mode(world),
        "log_range": {"from_seq": int(all_events[0]["seq"]), "to_seq": head.seq},
        "repair_epoch": epoch,
        "chain": {
            "genesis_prev_hash": all_events[0]["prev_hash"],
            "head_seq": head.seq,
            "head_hash": head.hash,
            "event_count": len(all_events),
        },
        "witness_checkpoints": [witness.checkpoint(head.seq, head.hash, verify["ts"])],
        "roots": _roots(incident, alert, install, extend),
        "damage_set": {"damage_set_hash": damage.damage_set_hash, "members": members},
        "soundness": {
            "class": "unclaimed" if any(c["observed"] for c in channels) else "commission",
            "r5_fired": bool(extend),
            "r5_rounds": rounds,
            "r5_added_roots": sorted(extend),
        },
        "clean_set_merkle": sets["clean"],
        "repaired_set_merkle": sets["repaired"],
        "restored_versions": restored,
        "effects": effects,
        "tasks": tasks,
        "open_items": open_items,
        "invariants": results,
        "stopwatch": {
            "onset": _point(onset),
            "identified": _point(identified),
            "fenced": _point(install),
            "repaired": _point(repaired[-1]),
            "verified": _point(verify),
            "identify_seconds": _seconds(identified["ts"], onset["ts"]),
            "contain_seconds": _seconds(install["ts"], onset["ts"]),
            "repair_seconds": _seconds(repaired[-1]["ts"], install["ts"]),
        },
        "counts": {
            "damage_set": len(members),
            "restored": sum(r["mode"] in ("restore", "tombstone") for r in restored),
            "rederived": sum(r["mode"] == "rederive" for r in restored),
            "effects_cancelled": sum(e["action"] == "cancelled" for e in effects),
            "effects_compensated": sum(e["action"] == "compensated" for e in effects),
            "tasks_redone": sum(t["disposition"] == "redone" for t in tasks),
            "tasks_cancelled": sum(t["disposition"] == "cancelled" for t in tasks),
            **(
                {"tasks_not_redone": not_redone}
                if (not_redone := sum(t["disposition"] == "not_redone" for t in tasks))
                else {}
            ),
            "open_items": len(open_items),
            "clean_versions_untouched": sets["clean"]["leaf_count"],
        },
        "unmediated_channels": channels,
        "twin": _twin_block(twin, facts, sets, restored),
    }
    receipt["signature"] = sign_receipt(receipt, signing_key, "rb-run-key")
    files = _files(world, facts, receipt, sets, results, invariants, all_events)
    files.update(twin.files() if twin is not None else {})
    meta = {
        "schema_version": 1,
        "bundle_id": f"bnd_{incident.incident_id}",
        "incident_id": incident.incident_id,
        "run_id": incident.run_id,
        "gateway_id": world.core.gateway_id,
        "mode": _mode(world),
        "created_at": verify["ts"],
        "log_range": receipt["log_range"],
        "contracts": CONTRACTS,
    }
    return Bundle(
        receipt, files, public_key_b64(signing_key), witness.public_key, incident.incident_id, meta
    )


# ----- parts ---------------------------------------------------------------------------------


def _alert(facts: _Facts, roots: Sequence[str]) -> Event | None:
    for e in facts.events:
        p = e["payload"]
        if e["kind"] != "alert":
            continue
        named = {c["ref"] for c in p.get("root_candidates", [])} | {
            s["subject"] for s in p.get("signals", []) if s.get("subject")
        }
        if p.get("incident_id") == facts.incident_id or named & set(roots):
            return e
    return None


def _roots(
    incident: Incident, alert: Event | None, install: Event, extend: Mapping[str, Event]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ref in incident.roots:
        if alert is not None:
            evidence = [
                {
                    "signal": str(s["detector"]),
                    "strength": str(s["strength"]),
                    "event_seq": alert["seq"],
                    "detail": str(s.get("detail", "")),
                }
                for s in alert["payload"]["signals"]
            ]
            out.append(
                {
                    "ref": ref,
                    "named_by": "detector",
                    "named_at_seq": alert["seq"],
                    "evidence": evidence,
                }
            )
        else:
            out.append(
                {
                    "ref": ref,
                    "named_by": "operator",
                    "named_at_seq": install["seq"],
                    "evidence": [
                        {
                            "signal": "operator.named_root",
                            "strength": "hard",
                            "event_seq": install["seq"],
                            "detail": "named when the fence was installed",
                        }
                    ],
                }
            )
    for ref, event in sorted(extend.items()):
        out.append(
            {
                "ref": ref,
                "named_by": "repair_extension",
                "named_at_seq": event["seq"],
                "evidence": [
                    {
                        "signal": "r5.footprint_change",
                        "strength": "hard",
                        "event_seq": event["seq"],
                        "detail": str(event["payload"]["detail"]),
                    }
                ],
            }
        )
    return out


def _merkle_sets(
    world: World, facts: _Facts, damage: DamageSet, view: InMemoryLedgerView, cutoff: int
) -> dict[str, dict[str, Any]]:
    damaged_keys = {v.key for ref in damage.refs if (v := facts.by_id.get(ref)) is not None}
    first: dict[str, _Version] = {}
    for v in facts.versions:
        first.setdefault(v.key, v)
    # A key with any version written in a repair epoch is repair-touched: a redone task can update
    # a record that was never damaged because the original task died before it wrote (D00-62).
    created_keys = {v.key for v in facts.versions if v.epoch >= 1}
    repair_keys = damaged_keys | created_keys
    before: list[dict[str, str]] = []
    after: list[dict[str, str]] = []
    repaired: list[dict[str, str]] = []
    concurrent: list[str] = []
    for key in sorted({v.key for v in facts.versions}):
        live = facts.live(key)
        assert live is not None
        if key in repair_keys:
            repaired.append(_leaf(live))
            continue
        then = facts.live(key, cutoff)
        # A clean record that a clean lane wrote after the fence is concurrent (bundle.md
        # section 4, D00-62): repair did not write it and its live version moved by design, so it
        # is in neither clean set. The receipt lists it, and a verifier derives the same list.
        if then is not None and then.version_id == live.version_id:
            before.append(_leaf(then))
            after.append(_leaf(live))
        else:
            concurrent.append(key)
    return {
        "clean": {
            "leaf_count": len(before),
            "root_before": merkle_root(before),
            "root_after": merkle_root(after),
            "concurrent_keys": concurrent,
        },
        "repaired": {"leaf_count": len(repaired), "root": merkle_root(repaired)},
        "clean_leaves": {"before": before, "after": after},
        "repaired_leaves": {"all": repaired},
    }


def _restored(
    facts: _Facts, damage: DamageSet, view: InMemoryLedgerView
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, str]]]:
    out: list[dict[str, Any]] = []
    unrepaired: list[tuple[str, str, str, str]] = []
    for member in damage:
        if not member.ref.startswith("version:"):
            continue
        tainted = facts.by_id.get(member.ref)
        meta = view.version(member.ref)
        key = tainted.key if tainted else (meta.record_key if meta else "")
        table = tainted.table if tainted else (meta.table if meta else "")
        redo = [
            v
            for v in facts.versions
            if v.key == key and v.epoch >= 1 and v.task_id in facts.redo_tasks
        ]
        restore = [
            v for v in facts.versions if v.key == key and v.epoch >= 1 and v.has_restored_from
        ]
        last_redo = max(redo, key=lambda v: v.order, default=None)
        last_restore = max(restore, key=lambda v: v.order, default=None)
        final: _Version | None
        if last_redo is not None and (last_restore is None or last_redo.order > last_restore.order):
            final, mode = last_redo, "rederive"
            step = next(
                (
                    e
                    for e in facts.steps
                    if e["payload"]["step"] == "redo_task"
                    and e["payload"].get("redo_task") == f"task:{final.task_id}"
                ),
                None,
            )
        elif last_restore is not None:
            final = last_restore
            mode = (
                "tombstone" if final.op == "delete" and final.restored_from is None else "restore"
            )
            step = next(
                (
                    e
                    for e in facts.steps
                    if e["payload"]["step"] == mode
                    and f"record={key};" in e["payload"]["detail"]
                    and e["payload"]["result"] == "done"
                ),
                None,
            )
        else:
            unrepaired.append(
                (member.ref, key, "record", "no repair step has run for this record yet")
            )
            continue
        before = sha256_jcs(tainted.value if tainted else None)
        out.append(
            {
                "record_key": key,
                "table": table,
                "mode": mode,
                "tainted_version": member.ref,
                "result_version": final.version_id,
                "hash_before": before,
                "hash_after": sha256_jcs(final.value),
                "repair_event_seq": int(step["seq"]) if step else int(final.writer_seq or 1),
            }
        )
    return out, unrepaired


def _effects(
    facts: _Facts, damage: DamageSet, epoch: int, install: Event
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, str]]]:
    out: list[dict[str, Any]] = []
    pending: list[tuple[str, str, str, str]] = []
    for member in damage:
        if not member.ref.startswith("effect:"):
            continue
        submit = facts.submits[member.ref]
        p = submit["payload"]
        release = facts.releases.get(member.ref)
        cancel = facts.step("cancel_effect", member.ref)
        comp = facts.step("compensate_effect", member.ref)
        if cancel is not None and cancel["payload"]["result"] == "done":
            action, mode, step = "cancelled", "cancel", cancel
        elif comp is not None and comp["payload"]["result"] == "done":
            action, mode, step = (
                "compensated",
                str(facts.compensations[member.ref]["payload"]["mode"]),
                comp,
            )
        else:
            pending.append(
                (
                    member.ref,
                    member.ref,
                    "effect",
                    "the effect is still in force and needs an operator",
                )
            )
            continue
        covered = next(
            (f for f in facts.fences if member.ref in f["payload"].get("members_added", [])),
            install,
        )
        released = release is not None and release["seq"] < install["seq"]
        out.append(
            {
                "ref": member.ref,
                "kind": p["kind"],
                "class": p["class"],
                "state_at_fence": "executed" if released else "held",
                "action": action,
                "mode": mode,
                "idempotency_key": p["idempotency_key"],
                "amount_minor": p.get("amount_minor", 0),
                "currency": p.get("currency", "INR"),
                "external_ref": release["payload"].get("external_ref") if release else None,
                "compensating_external_ref": (
                    facts.compensations[member.ref]["payload"].get("external_ref")
                    if action == "compensated"
                    else None
                ),
                "repair_event_seq": step["seq"],
                "covered_at": _point(covered),
                "covering_latency_seconds": _seconds(covered["ts"], submit["ts"]),
            }
        )
    return out, pending


def _not_redone(step: Event | None) -> bool:
    """The finished `open_item` step that records an implicit task as not redone (D00-63)."""
    return (
        step is not None
        and step["payload"]["result"] == "done"
        and str(step["payload"]["detail"]).startswith((NOT_REDONE, CANNOT_RERUN))
    )


def _not_redone_note(step: Event) -> str:
    """The note of a not_redone task: the fixed text for an implicit task, the recorded reason
    (`not redone: <why>`) for a task the redo path could not re-run (D00-73)."""
    detail = str(step["payload"]["detail"])
    if detail.startswith(CANNOT_RERUN):
        return detail.removeprefix(CANNOT_RERUN).strip()
    return NOT_REDONE_NOTE


def _implicit_channels(events: Sequence[Event]) -> list[dict[str, Any]]:
    """The channels of every agent that has an implicit task (bundle.md section 7.4)."""
    agents = sorted(
        {
            str(e["agent_id"])
            for e in events
            if e["kind"] == "task_start" and e["payload"].get("mode") == "implicit"
        }
    )
    out: list[dict[str, Any]] = []
    for agent in agents:
        for channel, assumption, note in IMPLICIT_CHANNELS:
            out.append(
                {
                    "channel": channel,
                    "component": agent,
                    "observed": True,
                    "assumption": assumption,
                    "note": note,
                }
            )
    return out


def _tasks(
    facts: _Facts, damage: DamageSet, view: InMemoryLedgerView, epoch: int
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, str]]]:
    out: list[dict[str, Any]] = []
    pending: list[tuple[str, str, str, str]] = []
    for member in damage:
        if not member.ref.startswith("task:"):
            continue
        info = view.task(member.ref.split(":", 1)[1])
        base = {
            "ref": member.ref,
            "role": (info.role if info and info.role else "unknown"),
            "config_version": (
                info.config_version if info and info.config_version else "unversioned"
            ),
            "model_id": None,
            "prompt_hash": None,
            "epoch": epoch,
        }
        redo = facts.step("redo_task", member.ref)
        cancelled = facts.step("cancel_task", member.ref)
        skipped = facts.step("open_item", member.ref)
        if skipped is not None and _not_redone(skipped):
            out.append(
                {
                    **base,
                    "disposition": "not_redone",
                    "redo_task": None,
                    "as_of_seq": None,
                    "note": _not_redone_note(skipped),
                }
            )
        elif redo is not None and redo["payload"]["result"] == "done":
            out.append(
                {
                    **base,
                    "disposition": "redone",
                    "redo_task": redo["payload"]["redo_task"],
                    "as_of_seq": redo["payload"]["from_seq"],
                }
            )
        elif cancelled is not None:
            out.append({**base, "disposition": "cancelled", "redo_task": None, "as_of_seq": None})
        elif _external_dependent(facts.step("open_item", member.ref)):
            pending.append((member.ref, member.ref, "external_task", EXTERNAL_DEPENDENT_WHY))
        else:
            pending.append((member.ref, member.ref, "task", "the task has not been redone yet"))
    return out, pending


def _external_dependent(step: Event | None) -> bool:
    """The finished `open_item` step of a task that read an external task's output (D00-65)."""
    return (
        step is not None
        and step["payload"]["result"] == "done"
        and str(step["payload"]["detail"]).startswith(EXTERNAL_DEPENDENT)
    )


def _open_items(
    facts: _Facts,
    damage: DamageSet,
    pending: Sequence[tuple[str, str, str, str]],
    epoch: int,
) -> list[dict[str, Any]]:
    granted = {
        e["payload"]["target"]
        for e in facts.events
        if e["kind"] == "approval"
        and e["payload"]["incident_id"] == facts.incident_id
        and e["payload"]["decision"] == "granted"
        and e["payload"]["damage_set_hash"] == damage.damage_set_hash
    }
    plan_granted = None in granted
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ref, _key, kind, why in pending:
        seen.add(ref)
        if kind == "external_task":
            out.append(
                {
                    "ref": ref,
                    "why": why,
                    "proposed_action": "the owner re-runs the external task, then redo this task",
                    "approval": "not_required",
                }
            )
            continue
        gate = facts.step("compensate_effect", ref) or facts.step("open_item", ref)
        approval = "granted" if plan_granted or ref in granted else "pending"
        out.append(
            {
                "ref": ref,
                "why": why if gate is None else str(gate["payload"]["detail"]) or why,
                "proposed_action": f"approve and run the {kind} repair for {ref}",
                "approval": approval,
            }
        )
    for e in facts.steps:
        p = e["payload"]
        if p["step"] != "open_item" or p["target"] in seen or _not_redone(e):
            continue
        seen.add(p["target"])
        info = p["target"].startswith(("message:", "document:", "config:", "queue_item:"))
        out.append(
            {
                "ref": p["target"],
                "why": str(p["detail"]).split("; proposed")[0] or "needs a human",
                "proposed_action": "none: consumers are repaired as tasks"
                if info
                else "operator correction",
                "approval": "not_required"
                if info
                else ("granted" if plan_granted or p["target"] in granted else "pending"),
            }
        )
    return out


def _twin_block(
    twin: TwinState | None,
    facts: _Facts,
    sets: Mapping[str, Any],
    restored: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    if twin is None:
        return None
    state: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for key in sorted({v.key for v in facts.versions}):
        live = facts.live(key)
        if live is not None and live.value is not None:
            state[key] = (live.table, live.value)
    classes = {leaf["record_key"]: "clean" for leaf in sets["clean_leaves"]["after"]}
    for item in restored:
        classes[item["record_key"]] = "rederived" if item["mode"] == "rederive" else "restored"
    for key in state:
        classes.setdefault(key, "rederived")
    return twin.block(state, classes)


def _rows(facts: _Facts) -> dict[str, list[dict[str, Any]]]:
    rows: dict[str, list[dict[str, Any]]] = {}
    for key in sorted({v.key for v in facts.versions}):
        live = facts.live(key)
        if live is not None and live.value is not None:
            rows.setdefault(live.table, []).append(live.value)
    return rows


def _files(
    world: World,
    facts: _Facts,
    receipt: Mapping[str, Any],
    sets: Mapping[str, Any],
    results: Sequence[Mapping[str, Any]],
    invariants: Sequence[Mapping[str, Any]] | None,
    events: Sequence[Event],
) -> dict[str, bytes]:
    damaged = {m["ref"] for m in receipt["damage_set"]["members"]}
    lines: list[dict[str, Any]] = []
    for v in facts.versions:
        live = facts.live(v.key)
        if live is not None and live.version_id == v.version_id:
            status = "rederived" if v.task_id in facts.redo_tasks else "live"
        else:
            status = "reverted" if v.version_id in damaged else "superseded"
        lines.append(
            {
                "version_id": v.version_id,
                "record_key": v.key,
                "table": v.table,
                "op": v.op if v.writer_seq else ("create" if v.previous is None else "update"),
                "seq_no": v.order + 1,
                "value_hash": sha256_jcs(v.value),
                "value": v.value,
                "prev_version_id": v.previous,
                "writer_event_seq": v.writer_seq,
                "status": status,
                "rederived_from": None,
                "epoch": v.epoch,
            }
        )
    statement = world.bank.statement()
    by_id = {e["entry_id"]: e for e in statement["entries"]}
    if events and int(events[0]["seq"]) > 1:
        # A view that starts after the first event leaves out the bank entries made before it.
        began = _instant(events[0]["ts"])
        by_id = {
            k: e
            for k, e in by_id.items()
            if began is None or (_instant(e["created_at"]) or began) >= began
        }
    bank = {
        "schema_version": 1,
        "account": "rippleback-demo-operating",
        "exported_at": receipt["generated_at"],
        "entries": [
            {
                "bank_ref": e["entry_id"],
                "idempotency_key": e["idempotency_key"],
                "kind": BANK_KIND.get(e["entry_type"], e["entry_type"]),
                "amount_minor": abs(e["amount_minor"]),
                "currency": e["currency"],
                "state": "settled",
                "created_at": e["created_at"],
                "refund_of": e["refund_of"],
            }
            for e in by_id.values()
        ],
    }
    definitions = list(invariants if invariants is not None else finance_invariants())
    receipt_bytes = _json(receipt)
    return {
        "receipt.json": receipt_bytes,
        "pubkey.ed25519.b64": (receipt["signature"]["public_key"] + "\n").encode("ascii"),
        "events.jsonl": _jsonl(list(events)),
        "state/versions.jsonl": _jsonl(lines),
        "state/clean_before.jsonl": _jsonl(sets["clean_leaves"]["before"]),
        "state/clean_after.jsonl": _jsonl(sets["clean_leaves"]["after"]),
        "state/repaired_after.jsonl": _jsonl(sets["repaired_leaves"]["all"]),
        "state/invariants.json": _json({"schema_version": 1, "invariants": definitions}),
        "bank/statement.json": _json(bank),
        "witness/checkpoints.jsonl": _jsonl(receipt["witness_checkpoints"]),
    }
