# contracts/strategy.md — the `RepairStrategy` interface

Owner: Shyam (the interface). Implemented by W08 (Rippleback's own strategy) and by W13 and W20
(baselines B1 to B7). Used by W11's scorer and by the console's comparison panel.

One interface, several strategies, the same incident: that is what makes the baseline comparison an
experiment rather than an anecdote. Every strategy runs on the same gateway, the same store and the
same recorded incident, each on its **own forked copy** of the database, and each is scored by the
same code.

---

## 1. The interface

```python
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal

ObjRef = str  # the obj_ref grammar of contracts/events.schema.json

@dataclass(frozen=True)
class Incident:
    incident_id: str
    run_id: str
    roots: tuple[ObjRef, ...]
    onset_seq: int
    identified_seq: int
    log_range: tuple[int, int]

@dataclass(frozen=True)
class StepPlan:
    kind: Literal[
        "restore", "tombstone", "rederive", "cancel_effect", "compensate_effect",
        "redo_task", "cancel_task", "open_item", "snapshot_restore", "quarantine",
    ]
    target: ObjRef
    detail: str = ""
    needs_approval: bool = False
    amount_minor: int | None = None

@dataclass(frozen=True)
class StrategyPlan:
    strategy: str
    incident_id: str
    steps: tuple[StepPlan, ...]
    touched_refs: frozenset[ObjRef]      # everything the plan will write to
    preview: dict[str, int]              # the counts shown in the console preview

@dataclass(frozen=True)
class StrategyResult:
    strategy: str
    incident_id: str
    steps_done: int
    steps_failed: int
    open_items: int
    first_epoch: int
    last_event_seq: int
    detail: dict[str, str]

class RepairStrategy(ABC):
    name: str                      # stable id used in results tables: "rippleback", "B1", ...
    uses_closure: bool             # True only for strategies allowed to call closure()

    @abstractmethod
    def plan(self, incident: Incident, view: "LedgerView") -> StrategyPlan: ...

    @abstractmethod
    def execute(self, plan: StrategyPlan, ctx: "RepairContext") -> StrategyResult: ...

    def preview(self, plan: StrategyPlan) -> dict[str, int]:
        return dict(plan.preview)
```

`LedgerView` is read-only access to the exported log: `events_in_seq_order()`,
`inputs_touching(ref)`, `outputs_after(task_id, seq)`, `versions_of(record_key)`,
`live_version(record_key)`, `effects_of(task_id)`, `task(task_id)`. It has no write methods, no
clock and no network. `RepairContext` provides the write side: `restore(version_ref)`,
`tombstone(record_key)`, `cancel_effect(effect_ref)`, `compensate_effect(effect_ref, mode)`,
`redo_task(task_ref, as_of_seq)`, `cancel_task(task_ref)`, `open_item(ref, why, proposed_action)`,
`snapshot_restore(seq)`, `quarantine(agent_id)`, plus `epoch` and `approvals`.

Rules every strategy obeys:

1. **Plan is pure.** `plan()` reads the view and returns a plan. It performs no writes, no I/O and no
   model calls, and it is deterministic: the same incident and view must give the same plan.
2. **Execution is logged.** Every step `execute()` performs becomes a `repair_step` event in a new
   repair epoch. Nothing is mutated outside `RepairContext`.
3. **Idempotent.** Running `execute()` twice on the same plan is a no-op the second time. Redo
   derives fresh idempotency keys from `(original_task_id, epoch)`.
4. **No ground truth.** A strategy must not read a fault manifest, the twin run or anything under
   `harness/faults`. Strategies that peek are not baselines.
5. **Forked state.** The scorer runs each strategy against a fork of the database taken at the
   fence. A strategy never sees another strategy's writes.
6. **`uses_closure`.** Only `rippleback`, B4 and B5 may call `closure()`. B1, B2, B3, B6 and B7
   must reach their decisions from their own definition, otherwise the comparison is rigged in our
   favour.

## 2. The strategies

| id | Name | Plan | What it is meant to show |
|---|---|---|---|
| `rippleback` | damage-led repair | Restore every tainted version to its latest untainted version, tombstone records created by tainted work, cancel held tainted effects, compensate released reversible and compensable ones, open-item released irreversible ones with a proposed correction, redo tainted tasks in log order with fresh contexts and as-of reads, cancel fault-only tasks. | The result: complete repair with clean work byte-identical. |
| `B1` | agent-only undo | Undo the writes of the faulty agent only; touch nothing downstream. | The common "kill the agent and roll back its changes" answer. Leaves the cascade in place. |
| `B2` | snapshot restore, no rerun | Restore the whole database to the onset sequence. No rerun. | Destroys every healthy change made after onset. |
| `B3` | snapshot restore plus rerun | Restore to onset, then rerun every task that ran after onset. | Correct but wasteful: measures the cost of not having a damage set. |
| `B4` | quarantine the branch | Contain the faulty branch: quarantine the agent, hold its pending effects, block reads of its writes. No repair of committed state. | Airlock-style online containment, reimplemented as a strategy on our gateway. |
| `B5` | quarantine plus rerun | B4, then rerun the quarantined tasks. | The strongest containment-based competitor. Its gap with `rippleback` on healthy retention is the hard comparison. |
| `B6` | source-only cancel | Cancel the pending effects of the faulty action and nothing else. | The native A2A / framework-level answer. |
| `B7` | time-travel rerun | Framework-native checkpoint rewind and rerun (LangGraph time travel). Only for the external-app segment. | Shows what an application's own mechanism can and cannot do. |

Each baseline documents its own semantics in `baselines/README.md`, including exactly which events
it reads to make its decision, so a reviewer can check that it is the fair version of its idea and
not a straw man.

## 3. What the scorer measures per strategy

From the ledger and the manifest, for every strategy on the same incident:

- repair recall: ground-truth tainted items put right ÷ ground-truth tainted
- healthy retention: ground-truth untainted items unchanged ÷ ground-truth untainted (by hash)
- wrong records left: ground-truth tainted record keys whose live value still differs from the twin
- healthy changes lost: ground-truth untainted record keys whose live value differs from the twin
- redo count and redo tokens, compensation count, open-item count
- irreversible leakage: tainted irreversible effects released
- wall-clock plan time and execute time

Comparisons are paired on the same seed. Repair success uses exact McNemar; retention uses a
cluster bootstrap or sign-flip test over runs. The scorer, not the strategy, decides what counts as
"put right", from the twin and the manifest.

## 4. Adding a strategy

A new strategy is a new class, a row in `baselines/README.md`, and an entry in the strategy
registry. It must not change this interface, the closure, or the scorer. If it cannot be expressed
through `RepairContext`, say so in your `NOTES.md` entry rather than widening the context quietly:
a strategy that needs privileged access is evidence about the design, and the paper should report it.
