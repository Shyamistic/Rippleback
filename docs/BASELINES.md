# Baselines B1 to B7, a negative control, and what the simulation shows

**Everything on this page ran on the simulation.** The `World` is the real `GatewayCore`, the real
store, the real outbox and a mock bank, all in one process, with scripted agents. No Docker stack,
no LLM, no detector. The numbers are what the code does on 1,600 simulated incidents. They are not
a measurement of Rippleback on a live system.

## What was run

Campaign 1 of W17 has 16 development fault families, 25 seeds and 4 episodes: 1,600 runs. Each run
here is repaired by Rippleback, by B1 to B7 and by the negative control, each on its own fresh
`World` that replays the same incident, so a strategy never sees another's writes (strategy.md
rule 5). That is 14,400 repairs. Every strategy is handed the true root. The agents are scripts.
Nothing is detected.

A run is a workload of 3 to 5 invoices (each paid by a payments task and booked by a reconciler
task), one invoice paid before the incident, and one fault. In half of the runs the payouts are
released before the repair (the hold window has passed), in the other half they are still held.
The fault has one of three shapes.

| Shape | The fault | Families it stands in for |
|---|---|---|
| `cascade` | a vendor-master task writes a wrong bank account; payments to that vendor, their payment records and the effects follow it | F01 F02 F03 F04 F05 F11 F12 |
| `record` | a task writes one or two invoice amounts ten times too large; payouts, payment records and ledger entries follow | F09 F10 F14 F15 |
| `effect` | a task pays one invoice twice and records the duplicate payment; the reconciler books it | F06 F07 F08 F13 F16 |

The families have no injectors in the `World` (W17's campaign 1 runs the same cascade for every
family and labels it from the manifest). The assignment above is mine and is arbitrary. A family's
row differs from another's only through its shape, its size and whether payouts were released, not
through its mechanism. Do not read the 16 rows as 16 independent tests.

## The strategies

See `baselines/README.md` for what each reads and does. In one line each:

- **rippleback**: the damage-led repair (restore, cancel, refund, redo from the first tainted
  input, extend by R5). The operator approves every step. When the root is a task it is cancelled,
  not redone.
- **B1** agent-only undo. **B2** snapshot restore to the onset, no rerun. **B3** B2 plus a whole
  rerun of every later task. **B4** quarantine and fence, no repair. **B5** B4 plus a whole rerun of
  the quarantined tasks. **B6** cancel the root task's held effects only. **B7** framework time
  travel: undo the root's write, replay every task since the onset, leave the bank alone.
- **NC**, the negative control: put back a random set of records written since the onset, as many
  as the damage set has record versions. It exists to show that the campaign metric can fail. It
  may use the damage set for its size; it is not a baseline.

## How a run is scored

The truth is the twin: the same workload run on a second `World` without the fault. A strategy does
not see it. For each record written at or after the onset, and for each effect submitted then, an
item is **tainted** if its value differs from the twin's and **healthy** if it equals it. An effect
is identified by its kind and payload; a payout that should exist and does not counts as tainted
too.

- **Repair recall**: tainted items that equal the twin after the repair, over tainted items.
- **Healthy retention**: healthy items that still equal the twin after the repair, over healthy
  items. A healthy record that was lost and rewritten with the same value counts as kept.
- **Wrong records left**: tainted records that still differ from the twin (a count per run).
- **Wrong effects left**: effects that differ from the twin and are still live, plus new wrong
  effects the strategy created (a reran payout that should not exist). A held effect that the fence
  will not release is contained, not live. A cancelled or refunded one is not live.
- **Tasks redone**: tasks started in a repair epoch as a redo of another task.
- **Effects compensated**: effects refunded or reversed.

Each cell is the mean over runs with a 95% interval from the cluster bootstrap of
`paper/stats/analysis.py` (2,000 resamples, resampling whole (family, seed) clusters, the four
episodes of a seed together). When every run agrees, the interval is the point.

## Results

<!-- RESULTS:START -->
### Overall (1,600 runs)

| Strategy | Repair recall | Healthy retention | Wrong records left | Tasks redone | Effects compensated | Wrong effects left |
|---|---|---|---|---|---|---|
| rippleback | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] | 0.00 [0.00, 0.00] | 2.53 [2.42, 2.63] | 0.69 [0.65, 0.74] | 0.00 [0.00, 0.00] |
| B1 | 0.336 [0.315, 0.359] | 0.792 [0.762, 0.822] | 1.80 [1.72, 1.88] | 0.00 [0.00, 0.00] | 0.74 [0.61, 0.87] | 3.49 [3.43, 3.55] |
| B2 | 0.610 [0.585, 0.637] | 0.000 [0.000, 0.000] | 1.49 [1.37, 1.61] | 0.00 [0.00, 0.00] | 2.11 [2.00, 2.23] | 4.02 [3.98, 4.06] |
| B3 | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] | 0.00 [0.00, 0.00] | 8.35 [8.26, 8.45] | 2.11 [2.00, 2.23] | 0.00 [0.00, 0.00] |
| B4 | 0.141 [0.134, 0.149] | 1.000 [1.000, 1.000] | 2.93 [2.82, 3.04] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 1.80 [1.70, 1.91] |
| B5 | 0.867 [0.860, 0.874] | 1.000 [1.000, 1.000] | 0.00 [0.00, 0.00] | 2.53 [2.42, 2.63] | 0.00 [0.00, 0.00] | 0.69 [0.65, 0.74] |
| B6 | 0.056 [0.047, 0.065] | 1.000 [1.000, 1.000] | 2.93 [2.82, 3.04] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 2.36 [2.23, 2.49] |
| B7 | 0.726 [0.721, 0.731] | 1.000 [1.000, 1.000] | 0.00 [0.00, 0.00] | 8.35 [8.26, 8.45] | 0.00 [0.00, 0.00] | 4.33 [4.27, 4.39] |
| NC | 0.101 [0.094, 0.107] | 0.718 [0.708, 0.729] | 2.40 [2.31, 2.49] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 2.53 [2.42, 2.63] |


### Repair recall by family

| Family | Shape | rippleback | B1 | B2 | B3 | B4 | B5 | B6 | B7 | NC |
|---|---|---|---|---|---|---|---|---|---|---|
| F01 | cascade | 1.00 [1.00, 1.00] | 0.18 [0.17, 0.19] | 0.46 [0.45, 0.46] | 1.00 [1.00, 1.00] | 0.12 [0.10, 0.14] | 0.84 [0.82, 0.87] | 0.00 [0.00, 0.00] | 0.73 [0.72, 0.73] | 0.09 [0.07, 0.10] |
| F02 | cascade | 1.00 [1.00, 1.00] | 0.17 [0.16, 0.18] | 0.45 [0.44, 0.46] | 1.00 [1.00, 1.00] | 0.17 [0.14, 0.20] | 0.89 [0.86, 0.92] | 0.00 [0.00, 0.00] | 0.72 [0.72, 0.73] | 0.09 [0.07, 0.10] |
| F03 | cascade | 1.00 [1.00, 1.00] | 0.18 [0.17, 0.19] | 0.45 [0.45, 0.46] | 1.00 [1.00, 1.00] | 0.14 [0.11, 0.17] | 0.87 [0.84, 0.90] | 0.00 [0.00, 0.00] | 0.73 [0.72, 0.73] | 0.09 [0.08, 0.11] |
| F04 | cascade | 1.00 [1.00, 1.00] | 0.18 [0.17, 0.19] | 0.45 [0.45, 0.46] | 1.00 [1.00, 1.00] | 0.15 [0.12, 0.18] | 0.88 [0.85, 0.91] | 0.00 [0.00, 0.00] | 0.73 [0.72, 0.73] | 0.09 [0.07, 0.11] |
| F05 | cascade | 1.00 [1.00, 1.00] | 0.18 [0.17, 0.19] | 0.45 [0.44, 0.46] | 1.00 [1.00, 1.00] | 0.15 [0.12, 0.17] | 0.87 [0.84, 0.90] | 0.00 [0.00, 0.00] | 0.73 [0.72, 0.73] | 0.09 [0.07, 0.10] |
| F06 | effect | 1.00 [1.00, 1.00] | 0.67 [0.67, 0.67] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.20 [0.17, 0.23] | 0.86 [0.83, 0.89] | 0.20 [0.17, 0.23] | 0.67 [0.67, 0.67] | 0.13 [0.09, 0.17] |
| F07 | effect | 1.00 [1.00, 1.00] | 0.67 [0.67, 0.67] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.19 [0.15, 0.23] | 0.86 [0.82, 0.89] | 0.19 [0.15, 0.23] | 0.67 [0.67, 0.67] | 0.13 [0.09, 0.16] |
| F08 | effect | 1.00 [1.00, 1.00] | 0.67 [0.67, 0.67] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.19 [0.16, 0.22] | 0.86 [0.83, 0.88] | 0.19 [0.16, 0.22] | 0.67 [0.67, 0.67] | 0.13 [0.10, 0.16] |
| F09 | record | 1.00 [1.00, 1.00] | 0.20 [0.20, 0.20] | 0.40 [0.40, 0.40] | 1.00 [1.00, 1.00] | 0.11 [0.09, 0.12] | 0.91 [0.89, 0.92] | 0.00 [0.00, 0.00] | 0.80 [0.80, 0.80] | 0.09 [0.08, 0.10] |
| F10 | record | 1.00 [1.00, 1.00] | 0.20 [0.20, 0.20] | 0.40 [0.40, 0.40] | 1.00 [1.00, 1.00] | 0.10 [0.07, 0.12] | 0.90 [0.87, 0.92] | 0.00 [0.00, 0.00] | 0.80 [0.80, 0.80] | 0.09 [0.07, 0.11] |
| F11 | cascade | 1.00 [1.00, 1.00] | 0.18 [0.17, 0.19] | 0.45 [0.45, 0.46] | 1.00 [1.00, 1.00] | 0.12 [0.09, 0.15] | 0.85 [0.82, 0.88] | 0.00 [0.00, 0.00] | 0.73 [0.72, 0.73] | 0.09 [0.07, 0.11] |
| F12 | cascade | 1.00 [1.00, 1.00] | 0.18 [0.17, 0.18] | 0.45 [0.45, 0.46] | 1.00 [1.00, 1.00] | 0.12 [0.09, 0.15] | 0.84 [0.82, 0.87] | 0.00 [0.00, 0.00] | 0.73 [0.72, 0.73] | 0.08 [0.06, 0.09] |
| F13 | effect | 1.00 [1.00, 1.00] | 0.67 [0.67, 0.67] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.14 [0.11, 0.17] | 0.81 [0.78, 0.84] | 0.14 [0.11, 0.17] | 0.67 [0.67, 0.67] | 0.13 [0.09, 0.17] |
| F14 | record | 1.00 [1.00, 1.00] | 0.20 [0.20, 0.20] | 0.40 [0.40, 0.40] | 1.00 [1.00, 1.00] | 0.09 [0.08, 0.11] | 0.89 [0.88, 0.91] | 0.00 [0.00, 0.00] | 0.80 [0.80, 0.80] | 0.10 [0.08, 0.12] |
| F15 | record | 1.00 [1.00, 1.00] | 0.20 [0.20, 0.20] | 0.40 [0.40, 0.40] | 1.00 [1.00, 1.00] | 0.10 [0.08, 0.12] | 0.90 [0.88, 0.92] | 0.00 [0.00, 0.00] | 0.80 [0.80, 0.80] | 0.09 [0.08, 0.11] |
| F16 | effect | 1.00 [1.00, 1.00] | 0.67 [0.67, 0.67] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.17 [0.15, 0.20] | 0.84 [0.81, 0.87] | 0.17 [0.15, 0.20] | 0.67 [0.67, 0.67] | 0.10 [0.07, 0.13] |


### Healthy retention by family

| Family | Shape | rippleback | B1 | B2 | B3 | B4 | B5 | B6 | B7 | NC |
|---|---|---|---|---|---|---|---|---|---|---|
| F01 | cascade | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.66 [0.64, 0.68] |
| F02 | cascade | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.64 [0.62, 0.66] |
| F03 | cascade | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.65 [0.63, 0.67] |
| F04 | cascade | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.64 [0.63, 0.66] |
| F05 | cascade | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.65 [0.63, 0.67] |
| F06 | effect | 1.00 [1.00, 1.00] | 0.33 [0.33, 0.33] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.86 [0.85, 0.87] |
| F07 | effect | 1.00 [1.00, 1.00] | 0.33 [0.33, 0.33] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.86 [0.85, 0.87] |
| F08 | effect | 1.00 [1.00, 1.00] | 0.33 [0.33, 0.33] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.86 [0.85, 0.87] |
| F09 | record | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.67 [0.64, 0.70] |
| F10 | record | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.64 [0.60, 0.67] |
| F11 | cascade | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.66 [0.64, 0.68] |
| F12 | cascade | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.63 [0.62, 0.65] |
| F13 | effect | 1.00 [1.00, 1.00] | 0.33 [0.33, 0.33] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.86 [0.85, 0.87] |
| F14 | record | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.67 [0.63, 0.71] |
| F15 | record | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.67 [0.64, 0.71] |
| F16 | effect | 1.00 [1.00, 1.00] | 0.33 [0.33, 0.33] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.86 [0.85, 0.87] |


### Wrong records left by family

| Family | Shape | rippleback | B1 | B2 | B3 | B4 | B5 | B6 | B7 | NC |
|---|---|---|---|---|---|---|---|---|---|---|
| F01 | cascade | 0.00 [0.00, 0.00] | 1.63 [1.53, 1.73] | 1.63 [1.53, 1.73] | 0.00 [0.00, 0.00] | 2.63 [2.53, 2.73] | 0.00 [0.00, 0.00] | 2.63 [2.53, 2.73] | 0.00 [0.00, 0.00] | 2.13 [2.00, 2.25] |
| F02 | cascade | 0.00 [0.00, 0.00] | 1.72 [1.63, 1.80] | 1.72 [1.63, 1.80] | 0.00 [0.00, 0.00] | 2.72 [2.63, 2.80] | 0.00 [0.00, 0.00] | 2.72 [2.63, 2.80] | 0.00 [0.00, 0.00] | 2.21 [2.09, 2.33] |
| F03 | cascade | 0.00 [0.00, 0.00] | 1.64 [1.55, 1.73] | 1.64 [1.55, 1.73] | 0.00 [0.00, 0.00] | 2.64 [2.55, 2.73] | 0.00 [0.00, 0.00] | 2.64 [2.55, 2.73] | 0.00 [0.00, 0.00] | 2.13 [1.99, 2.25] |
| F04 | cascade | 0.00 [0.00, 0.00] | 1.66 [1.56, 1.76] | 1.66 [1.56, 1.76] | 0.00 [0.00, 0.00] | 2.66 [2.56, 2.76] | 0.00 [0.00, 0.00] | 2.66 [2.56, 2.76] | 0.00 [0.00, 0.00] | 2.12 [2.01, 2.23] |
| F05 | cascade | 0.00 [0.00, 0.00] | 1.68 [1.59, 1.78] | 1.68 [1.59, 1.78] | 0.00 [0.00, 0.00] | 2.68 [2.59, 2.78] | 0.00 [0.00, 0.00] | 2.68 [2.59, 2.78] | 0.00 [0.00, 0.00] | 2.18 [2.07, 2.30] |
| F06 | effect | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 1.62 [1.50, 1.73] |
| F07 | effect | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 1.62 [1.51, 1.74] |
| F08 | effect | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 1.60 [1.51, 1.69] |
| F09 | record | 0.00 [0.00, 0.00] | 2.98 [2.80, 3.16] | 2.98 [2.80, 3.16] | 0.00 [0.00, 0.00] | 4.47 [4.20, 4.74] | 0.00 [0.00, 0.00] | 4.47 [4.20, 4.74] | 0.00 [0.00, 0.00] | 3.72 [3.48, 3.96] |
| F10 | record | 0.00 [0.00, 0.00] | 3.12 [2.90, 3.34] | 3.12 [2.90, 3.34] | 0.00 [0.00, 0.00] | 4.68 [4.35, 5.01] | 0.00 [0.00, 0.00] | 4.68 [4.35, 5.01] | 0.00 [0.00, 0.00] | 3.93 [3.70, 4.15] |
| F11 | cascade | 0.00 [0.00, 0.00] | 1.67 [1.57, 1.77] | 1.67 [1.57, 1.77] | 0.00 [0.00, 0.00] | 2.67 [2.57, 2.77] | 0.00 [0.00, 0.00] | 2.67 [2.57, 2.77] | 0.00 [0.00, 0.00] | 2.16 [2.02, 2.31] |
| F12 | cascade | 0.00 [0.00, 0.00] | 1.69 [1.63, 1.75] | 1.69 [1.63, 1.75] | 0.00 [0.00, 0.00] | 2.69 [2.63, 2.75] | 0.00 [0.00, 0.00] | 2.69 [2.63, 2.75] | 0.00 [0.00, 0.00] | 2.23 [2.11, 2.36] |
| F13 | effect | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 1.61 [1.48, 1.73] |
| F14 | record | 0.00 [0.00, 0.00] | 3.04 [2.84, 3.24] | 3.04 [2.84, 3.24] | 0.00 [0.00, 0.00] | 4.56 [4.26, 4.86] | 0.00 [0.00, 0.00] | 4.56 [4.26, 4.86] | 0.00 [0.00, 0.00] | 3.67 [3.48, 3.86] |
| F15 | record | 0.00 [0.00, 0.00] | 2.98 [2.80, 3.16] | 2.98 [2.80, 3.16] | 0.00 [0.00, 0.00] | 4.47 [4.20, 4.74] | 0.00 [0.00, 0.00] | 4.47 [4.20, 4.74] | 0.00 [0.00, 0.00] | 3.71 [3.50, 3.94] |
| F16 | effect | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 2.00 [2.00, 2.00] | 0.00 [0.00, 0.00] | 1.70 [1.61, 1.79] |


### Tasks redone by family

| Family | Shape | rippleback | B1 | B2 | B3 | B4 | B5 | B6 | B7 | NC |
|---|---|---|---|---|---|---|---|---|---|---|
| F01 | cascade | 3.26 [3.06, 3.46] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 7.86 [7.56, 8.20] | 0.00 [0.00, 0.00] | 3.26 [3.06, 3.46] | 0.00 [0.00, 0.00] | 7.86 [7.56, 8.20] | 0.00 [0.00, 0.00] |
| F02 | cascade | 3.44 [3.26, 3.60] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 8.16 [7.88, 8.44] | 0.00 [0.00, 0.00] | 3.44 [3.26, 3.60] | 0.00 [0.00, 0.00] | 8.16 [7.88, 8.44] | 0.00 [0.00, 0.00] |
| F03 | cascade | 3.28 [3.10, 3.46] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 7.96 [7.64, 8.30] | 0.00 [0.00, 0.00] | 3.28 [3.10, 3.46] | 0.00 [0.00, 0.00] | 7.96 [7.64, 8.30] | 0.00 [0.00, 0.00] |
| F04 | cascade | 3.32 [3.12, 3.52] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 7.86 [7.54, 8.18] | 0.00 [0.00, 0.00] | 3.32 [3.12, 3.52] | 0.00 [0.00, 0.00] | 7.86 [7.54, 8.18] | 0.00 [0.00, 0.00] |
| F05 | cascade | 3.36 [3.18, 3.56] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 8.16 [7.78, 8.54] | 0.00 [0.00, 0.00] | 3.36 [3.18, 3.56] | 0.00 [0.00, 0.00] | 8.16 [7.78, 8.54] | 0.00 [0.00, 0.00] |
| F06 | effect | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 9.12 [8.86, 9.38] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 9.12 [8.86, 9.38] | 0.00 [0.00, 0.00] |
| F07 | effect | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 9.16 [8.82, 9.52] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 9.16 [8.82, 9.52] | 0.00 [0.00, 0.00] |
| F08 | effect | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 9.12 [8.76, 9.48] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 9.12 [8.76, 9.48] | 0.00 [0.00, 0.00] |
| F09 | record | 2.98 [2.80, 3.16] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 7.96 [7.70, 8.24] | 0.00 [0.00, 0.00] | 2.98 [2.80, 3.16] | 0.00 [0.00, 0.00] | 7.96 [7.70, 8.24] | 0.00 [0.00, 0.00] |
| F10 | record | 3.12 [2.90, 3.34] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 7.94 [7.62, 8.26] | 0.00 [0.00, 0.00] | 3.12 [2.90, 3.34] | 0.00 [0.00, 0.00] | 7.94 [7.62, 8.26] | 0.00 [0.00, 0.00] |
| F11 | cascade | 3.34 [3.14, 3.54] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 8.00 [7.68, 8.30] | 0.00 [0.00, 0.00] | 3.34 [3.14, 3.54] | 0.00 [0.00, 0.00] | 8.00 [7.68, 8.30] | 0.00 [0.00, 0.00] |
| F12 | cascade | 3.38 [3.26, 3.50] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 8.14 [7.86, 8.40] | 0.00 [0.00, 0.00] | 3.38 [3.26, 3.50] | 0.00 [0.00, 0.00] | 8.14 [7.86, 8.40] | 0.00 [0.00, 0.00] |
| F13 | effect | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 9.02 [8.74, 9.28] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 9.02 [8.74, 9.28] | 0.00 [0.00, 0.00] |
| F14 | record | 3.04 [2.84, 3.24] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 7.96 [7.62, 8.30] | 0.00 [0.00, 0.00] | 3.04 [2.84, 3.24] | 0.00 [0.00, 0.00] | 7.96 [7.62, 8.30] | 0.00 [0.00, 0.00] |
| F15 | record | 2.98 [2.80, 3.16] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 8.04 [7.66, 8.42] | 0.00 [0.00, 0.00] | 2.98 [2.80, 3.16] | 0.00 [0.00, 0.00] | 8.04 [7.66, 8.42] | 0.00 [0.00, 0.00] |
| F16 | effect | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 9.20 [8.84, 9.56] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 9.20 [8.84, 9.56] | 0.00 [0.00, 0.00] |


### Effects compensated by family

| Family | Shape | rippleback | B1 | B2 | B3 | B4 | B5 | B6 | B7 | NC |
|---|---|---|---|---|---|---|---|---|---|---|
| F01 | cascade | 0.92 [0.78, 1.06] | 0.00 [0.00, 0.00] | 2.20 [1.90, 2.49] | 2.20 [1.90, 2.49] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F02 | cascade | 0.69 [0.50, 0.88] | 0.00 [0.00, 0.00] | 1.64 [1.19, 2.08] | 1.64 [1.19, 2.08] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F03 | cascade | 0.82 [0.62, 1.04] | 0.00 [0.00, 0.00] | 1.95 [1.48, 2.45] | 1.95 [1.48, 2.45] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F04 | cascade | 0.74 [0.55, 0.94] | 0.00 [0.00, 0.00] | 1.71 [1.29, 2.15] | 1.71 [1.29, 2.15] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F05 | cascade | 0.79 [0.62, 0.96] | 0.00 [0.00, 0.00] | 1.91 [1.51, 2.31] | 1.91 [1.51, 2.31] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F06 | effect | 0.41 [0.32, 0.50] | 2.10 [1.60, 2.60] | 2.10 [1.60, 2.60] | 2.10 [1.60, 2.60] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F07 | effect | 0.43 [0.32, 0.54] | 2.18 [1.62, 2.69] | 2.18 [1.62, 2.69] | 2.18 [1.62, 2.69] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F08 | effect | 0.43 [0.35, 0.51] | 2.17 [1.75, 2.62] | 2.17 [1.75, 2.62] | 2.17 [1.75, 2.62] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F09 | record | 0.70 [0.56, 0.84] | 0.00 [0.00, 0.00] | 1.86 [1.49, 2.22] | 1.86 [1.49, 2.22] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F10 | record | 0.77 [0.59, 0.95] | 0.00 [0.00, 0.00] | 2.11 [1.64, 2.58] | 2.11 [1.64, 2.58] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F11 | cascade | 0.91 [0.68, 1.12] | 0.00 [0.00, 0.00] | 2.20 [1.69, 2.69] | 2.20 [1.69, 2.69] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F12 | cascade | 0.92 [0.72, 1.12] | 0.00 [0.00, 0.00] | 2.24 [1.80, 2.68] | 2.24 [1.80, 2.68] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F13 | effect | 0.57 [0.48, 0.66] | 2.91 [2.46, 3.36] | 2.91 [2.46, 3.36] | 2.91 [2.46, 3.36] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F14 | record | 0.78 [0.67, 0.89] | 0.00 [0.00, 0.00] | 2.10 [1.79, 2.41] | 2.10 [1.79, 2.41] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F15 | record | 0.73 [0.57, 0.88] | 0.00 [0.00, 0.00] | 2.00 [1.51, 2.46] | 2.00 [1.51, 2.46] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |
| F16 | effect | 0.48 [0.40, 0.56] | 2.48 [2.03, 2.94] | 2.48 [2.03, 2.94] | 2.48 [2.03, 2.94] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] |

<!-- RESULTS:END -->

The results JSON with every run is `docs/baselines_campaign1_runs.json.gz`; the summary is
`docs/baselines_campaign1_summary.json`.

## Reading the table

- **The negative control fails, as it should.** Its repair recall and its healthy retention are
  both below Rippleback's, and their 95% intervals do not overlap (the summary file records the
  test). If it had scored near Rippleback the metric would not have been measuring repair.
- **Rippleback's 1.000 is a ceiling, not an estimate.** All 1,600 runs agree, so the bootstrap
  interval collapses. With 1,600 runs and no failure the 95% exact lower bound on the share of runs
  repaired fully is 0.998. It holds for scripted agents that a redo reproduces exactly, a root
  that is given, and three incident shapes.
- **B3 matches Rippleback on recall and retention here.** Its price is work: it reruns every later
  task and compensates every later effect. The gap that matters is `Tasks redone` and `Effects
  compensated`. With scripted agents a rerun reproduces the twin exactly. With LLM agents a rerun
  is only the same in distribution, and a rerun that reads current state may read another task's
  new output. This simulation does not test that.
- **B5 is the strongest containment competitor** and loses only the released effects, which its
  definition leaves alone.
- **B1 and B6 are cheap and leave the cascade.** **B2 keeps nothing done after the onset.**
  **B4 contains and repairs nothing. B7 repairs the records and leaves every effect.**

## What the simulation can show

- That the strategies are implemented behind one interface, run on the same incident and are
  scored by the same code.
- How much each of them leaves wrong, destroys or redoes when the root is known and the agents are
  deterministic.
- That the metric can fail (the negative control).

## What it cannot show

- **Detection.** The true root is given. Nothing here says the monitor finds it, or how fast.
- **LLM agents.** The agents are scripts. A redo reproduces a script exactly, so the repair
  recall of every rerun strategy is an upper bound. Twin equality for LLM agents is in
  distribution (`bundle.md` section 7.3).
- **16 mechanisms.** There are three shapes. The families share them.
- **The real stack.** No network isolation, no Postgres, no real bank or mail, no concurrent
  load. The Docker campaign is `harness/docker_campaign.py`, not run here.
- **Approval.** Rippleback's compensations above the auto-approval limit wait for a person. Here a
  person approves every step at once. The baselines have no approval gate.
- **Unseen families.** The held-out families are not in this campaign.

## Reproduce

```powershell
.\.venv\Scripts\python.exe -m baselines.campaign run --output campaign1.json --workers 4
.\.venv\Scripts\python.exe -m baselines.campaign report --input campaign1.json `
    --summary docs\baselines_campaign1_summary.json --markdown docs\BASELINES.md
```

The run took 17.6 minutes with four workers at below-normal priority. `pytest tests/baselines`
runs every strategy on five incidents.
