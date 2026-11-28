# Baselines B1 and B2

| Strategy | Semantics |
|---|---|
| B1, agent-only undo | Starting at `incident.onset_seq`, restore or tombstone writes by the root task's agent, cancel its held effects, compensate its released reversible/compensable effects, and open items for its released irreversible effects. Downstream work is left untouched and nothing is re-run. `uses_closure = False`. |
| B2, snapshot restore | Starting at `incident.onset_seq`, restore or tombstone every write after the onset and cancel, compensate, or open-item every effect submitted after it. No downstream work is re-run. `uses_closure = False`. |

Both plans are pure and execute only through `RepairContext`. The fake context in `_fakes.py` is intentionally small and is replaced by W08's executor at integration time. Compensation keys use `rb-comp:<incident_id>:<epoch>:<effect_id>` in the real executor; redone-task keys use `rb-repair:<incident_id>:<epoch>:<original_task_id>:<k>`. These baselines do not redo tasks, so only compensation keys are emitted here.

The experiment-plan table describes B2 as “snapshot restore, no rerun”; strategy.md uses the same semantics. No difference was found for these two strategies.
