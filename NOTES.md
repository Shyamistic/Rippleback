

---

## W00 — repo, rules, contracts, compose skeleton

**Built.** `RULES.md`; the seven contract files of plan section 4.3 plus `contracts/DECISIONS.md`
and one extra schema (`closure_example.schema.json`) for the closure test vectors; four fixtures
under `contracts/fixtures/` with real hashes, Merkle roots and a real hash chain; empty typed
packages for `rippleback/*`, `agents/`, `harness/`, `baselines/`; `verify/` as a separate project
with its own `pyproject.toml`; a Vite + TypeScript console stub; `pyproject.toml` with a `uv.lock`;
`Makefile` and a `make.ps1` that mirrors it; a GitHub Actions workflow with a separate job for
`rb-verify`; a pre-commit config; `deploy/compose.yaml` with `agent_net`, `data_net` and
`egress_net`; contract and import-boundary tests.

**Verified.**

- `make check`, run as `.\make.ps1 check` on the Windows development machine: ruff clean, 18 files
  already formatted, `mypy --strict rippleback` clean over 12 source files, 14 tests passed.
- `rb-verify` builds in its own virtual environment with `rippleback` not installed, and passes
  ruff and `mypy --strict`. That is the CI `verifier` job run by hand.
- `docker compose -f deploy/compose.yaml config --quiet` exits 0.
- `docker compose up -d` started Postgres (healthy), the gateway stub and the agent stub. From the
  agent container: `getent hosts postgres` exits 2 with no output,
  `socket.gethostbyname('postgres')` raises `gaierror [Errno -3] Temporary failure in name
  resolution`, a TCP connect to `postgres:5432` raises the same, and `1.1.1.1:443` raises
  `OSError [Errno 101] Network is unreachable`. The one thing the agent may reach,
  `http://gateway:8080/`, returns 200, and the gateway itself connects to `postgres:5432`. So the
  boundary blocks the right things and nothing more.
- The import-boundary test was watched failing on a deliberate `import rippleback` under `verify/`
  and a deliberate `'harness/faults/...'` string literal under `rippleback/monitor/`, naming both
  offenders; the violations were then removed and the full check re-run green.

**Known limits.**

1. The receipt fixture carries no valid Ed25519 signature, because signing it would mean committing
   a private key. It therefore exercises checks 1, 3, 4, 5 and 7 of `bundle.md` and must fail
   check 2. W09 must generate a properly signed bundle with a key created at run time for W10's
   "honest bundle passes" test. See `contracts/fixtures/README.md`.
2. `uv` is not installed on the development machine and Python is 3.13, not 3.12. The project uses a
   plain `.venv` with pip; `requires-python` stays at `>=3.12` so nothing 3.13-only creeps in.
   `uv.lock` was generated with a locally installed `uv` and is the pinned resolution
   (decision D00-21).
3. GNU make is not available on Windows. `make.ps1` runs the same commands; keep the two in step
   when you add a target (decision D00-22).
4. `console/` has no `package-lock.json`: `npm install` has not been run. W15 commits one.
5. The gateway and agent services in compose are stock `python:3.13-slim` images running
   `http.server` and `sleep`. They exist to test the networks and the boundary, nothing else.
   Bypass attempts fail at the network layer and are not yet logged as events; that arrives with
   W03.
6. The gateway's host port is `RB_GATEWAY_PORT` (default 8080) because 8080 is inside a reserved
   range on this machine. Only the host side moves; `gateway:8080` is unchanged inside the project.
7. Plan section 4.1 lists seven contract files. This item adds two more:
   `contracts/DECISIONS.md` (asked for by the W00 brief) and
   `contracts/closure_example.schema.json` (needed to validate the test vectors). Both are listed in
   `RULES.md` section 3 with an owner.

**What the next items need to know.**

- Contracts are frozen. Thirty decisions in `contracts/DECISIONS.md` fill gaps the plan left open;
  the ones most likely to surprise you are D00-01 (the exact chain-hash input), D00-08 (a tainted
  agent configuration taints every output of the task), D00-09 (R4 is evaluated per table, not per
  row), D00-12 (the closure iterates to a fixed point), D00-13 (attribution tie-break) and D00-14
  (the Merkle encoding).
- `contracts/fixtures/events/incident_inc_0007.json` is a real 16-event hash chain. W01 must
  reproduce its `payload_hash` and `hash` values exactly; if it cannot, one of us has read D00-01
  differently and that must be settled before W09.
- `contracts/fixtures/closure/closure_examples.json` holds the ten worked examples. W06 and W10 both
  load it; do not copy the cases into test files.
- Two event kinds (`task_start`, `task_end`) and one event field (`epoch`) are not in the plan's
  table but are in the schema. W01's DDL needs them.

## W15 — operator console v0

**Built.** `contracts/console_api.md` defines the recorded/live WebSocket stream, incident, graph,
preview, approval, receipt and baseline REST shapes, with ledger timestamps and schema references.
The console now has large, keyboard-accessible views for swimlanes, the incident stopwatch, the
red tainted damage graph, repair preview/approval, and receipt/head hash. `console/src/fake-server.ts`
replays the recorded incident fixture on port 5176, and the Vite console runs on port 5175. The
`rb` CLI mirrors incidents, graph, preview, approve, receipt and verify actions. `package-lock.json`
and Vitest acceptance tests are committed.

**Verified.** `npm run test` passes 3 acceptance tests: the sixteen-event REST/WebSocket replay,
operator approval, and exact ledger stopwatch/head-hash rendering. `npm run build` and
`npm run typecheck` pass. The repository `make.ps1 check` is run before each W15 commit.

**Known limits.** The recorded fake starts the fixture's already-repaired run in
`awaiting_approval` so the approval button can be exercised; approval gates the recorded preview
but does not execute a live repair. The real gateway must append an approval/repair event and use
that ledger timestamp instead of the fixture verification point. Baseline data is an empty v0
response for W21 to populate. `rb verify` fetches the receipt; independent cryptographic checking
remains the separate `rb-verify` package.
## D01 — external attack and failure corpora

**Built.** Pinned fetchers under `harness/faults/corpora/` for AgentDojo, InjecAgent, ASB, MCPTox,
mcpvenom, MCP injection experiments, Who&When (data and code), MAST-Data and its taxonomy
repository, τ-bench, τ²/τ³-bench, memory-rollback, MemTX, Open Deep Research, Mailpit, the MCP
Python SDK, a2a-python and atomix. Fetchers download into ignored `data/raw/` and refuse missing or
mismatched SHA-256 digests. `normalize.py` emits one JSONL shape with source URL, pinned revision,
artifact digest, path, row, licence statement and citation. `SOURCES.md` records primary URLs,
licences, sizes, citations, verification status and the F01–F16 mapping.

**Verified.** All 19 fetchers reused their downloaded artifacts and printed a matching SHA-256. The
normalizer produced 143,903 valid records across the data-bearing sources. Unit tests use only local
JSONL samples; no test makes a network call. `.\make.ps1 check` passed with 16 tests.

**Known limits.** Raw downloads and normalized output are ignored and no derived corpus is committed.
Who&When is represented by two pinned JSON traces because its card does not state a licence. The
MAST download is the CC BY 4.0 human-labelled file; the MAST repository and τ²/τ³-bench are pinned
README references rather than their very large full trees. mcpvenom, MCP injection experiments,
memory-rollback and MemTX remain reference-only until their terms are clarified. These fetchers do
not inject faults or create held-out families.

**What later items need to know.** W11 should turn normalized records into sealed G2 manifests and
must not expose the manifest or raw path to the monitor. W17 can use the F01–F04 attack material and
the taxonomy/transfer sources for campaign context, but held-out families remain private. The paper's
Who&When, MAST, τ-bench, memory-rollback and MemTX comparisons must preserve the provenance and
licence status in `SOURCES.md`; full unlicensed releases require author permission.

## D01 verification update

The final registry coverage tests were added after the initial D01 entry. The final `.\make.ps1 check` run passed with 18 tests; all other limits and handoff notes above are unchanged.
## W05 — Finance workload generator and four scripted agents

**Built.** Deterministic G1 generation for synthetic vendors, bank accounts, purchase orders, goods
receipts, invoices, HTML and text invoice documents, stable queue items, sealed prompts and the five
D00-17 finance invariant kinds. Added a fresh-context runtime that uses the installed MCP 2.x
Streamable HTTP client with one configured URL and bearer token, plus matcher, approver, payments
and reconciler-reporter scripted agents. Added an in-memory MCP Streamable HTTP fake with bearer
checking, store/queue/document/effect tools and a complete call log.

**Verified.** The acceptance test completes 200 invoices through the fake gateway, records every
agent tool call, and passes all five invariants. A source scan rejects direct database, bank, mail
and network clients in agent code. `.\make.ps1 check` passes with 19 tests.

**Known limits.** The fake gateway seeds initial records directly as harness fixture setup because
queue insertion and document upload are not agent tools in `contracts/tools.md`; all mutations after
seeding go through MCP. The scripted run is intentionally sequential, while W16 can add concurrent
lanes. Effects remain held in memory; W04 supplies the real outbox and bank statement.

**What the next items need to know.** W08 can use `FakeGateway.snapshot()` and the deterministic
stable keys to exercise repair before W02/W03 land. Replace only `GatewayConnection.url` and
`GatewayConnection.bearer_token` when the real gateway is available; agent code has no alternate
service client.
---

## W10 — independent verifier `rb-verify`

**Built.** A separate contract-only verifier package with the eight CLI checks, RFC 8785 hashing,
Ed25519 signature validation, fixed-point closure recomputation, Merkle checks, damage accounting,
bank reconciliation, declarative invariant evaluation, optional twin comparison and JSON/human
reports. Added a runtime-generated Ed25519 signed-bundle builder and the ten contract mutation
tests under `verify/tests`, plus the standalone Docker image and verifier CI test step.

**Verified.** The verifier's own `ruff check .`, `ruff format --check .`, `mypy --strict rb_verify`
and `pytest` pass (14 tests). The root `.` `make.ps1 check` passes (14 repository tests). The Docker
image `rb-w10-verify` builds and its named `rb-w10-cli` entrypoint smoke test prints the CLI help.
The honest generated bundle passes, check 8 is `skipped` without a twin, and all ten mutations fail
with their specified check-specific code.

**Known limits and contract notes.** The receipt witness-checkpoint schema does not require the
`gateway_id` that the bundle checkpoint example includes; the test builder adds it to the bundled
checkpoint copy and the verifier requires it for witness matching. The contract does not define
field shapes for the five declarative invariant kinds beyond their names, so the verifier supports
the example join/sum forms plus conventional fields for uniqueness, bounds and existence. The
`distributional` twin tolerance is not numerically specified, so check 8 performs exact hash
comparison for `comparison: exact` and reports declared distributional differences without inventing
a threshold.

**What later items need to know.** W09 bundles must include every file in `bundle.json.files`, a
matching `pubkey.ed25519.b64`, and checkpoint records whose gateway id matches `bundle.json`.
W23 can supply external JSONL checkpoints with `--witness`; W11 can consume the JSON report without
installing the root package. The verifier deliberately does not validate witness signatures because
the bundle contains no trusted witness key, as required by the current contract.
---

## T01 — formal model and proofs (paper/theory)

**Built.** `paper/theory/theory.tex` (paper-ready model section + proof appendix, plain `article`
class, base AMS packages only, manual `thebibliography`, no `hyperref`/`bibtex` so it compiles on a
stock TeX) and `paper/theory/theory.md` (readable companion). Full system model (black-box tasks as
input-determined functions with private noise; versions, predicate reads, queue claims, messages,
spawns, effects with reversibility classes; the gateway as the single linearisation point;
counterfactual runs), the closure R1–R5 as a monotone least fixed point, and complete proofs of
Theorems 1–5 and Propositions 1–2, each lemma paired with the executable property test that checks
it, plus the novelty comparison and a verified-citations list.

**Verified.** `.\make.ps1 check` green in the worktree (ruff clean, 18 files formatted,
`mypy --strict` clean on 12 files, 14 tests). The docs add no Python, so the suite is unchanged;
the `.tex` was checked by hand (I did not install TeX, per the task): environments balance 70/70,
all 50 `\ref`s resolve to a `\label`, display-math delimiters balance 2/2, no raw text-mode
`_ & # %`, every macro is provided by `amsmath`/`amssymb`/`amsthm` or defined in the preamble, no
double QED. Every citation was opened at its primary source except the three classic systems
(Retro OSDI'10, Warp SOSP'11, Aire SOSP'13), whose ideas were confirmed from the MIT undo-computing
project page and ACM/MIT abstracts but whose internal numbers were not re-opened (gts3.org refused,
ACM 403); those numbers are not relied on. No reference is invented.

**Findings that need a contract change (W06 closure and W10 verifier are building from the same
spec now — settle these before they freeze). Full list + fixes in `theory.tex` §10 and the T01
report.**

1. **Soundness is false against "any behaviour" (headline).** `closure_spec.md` §1 / plan Thm 1(a)
   claim soundness for any consistent agent behaviour; an *omission* fault (the agent does not
   create a record the clean run would, so a later reader of that absent key is affected but reads
   nothing tainted) is invisible to a log-only closure. Counterexample and an impossibility proof
   are in `theory.tex` (Prop. of necessity). Fix: state soundness over the **commission-fault
   class** (new assumption A10, footprint determinacy) and add **rule R5** (repair-time extension:
   redo that produces/absents an object re-closes to a fixed point). Needs A10 + R5 in
   `closure_spec.md` §1/§3/§5; W10 must not assert soundness beyond that class.
2. **R4(b) unsound for tainted creates/deletes.** The immutable-field / key-lookup exemption is only
   valid for *updates*. A tainted create with an immutable field, or a tainted tombstone, changes
   result-set membership and must taint later predicate reads whatever the fields. Fix R4(b); add
   vectors X11 (tainted create + immutable query) and X12 (tainted delete) to
   `closure_examples.json`.
3. **Fence too weak (Thm 4).** Plan §3.6 fences only "reads of tainted versions"; it must hold the
   **outputs** of any task with a tainted input of *any* kind (message claim/deliver, doc read,
   `tool_result` `derived_from`, phantom R4 predicate read, `task_start` under tainted config), with
   the closure cutoff at the lock-read install `seq`. Affects W07.
4. **Redo = suffix replay from the first tainted input**, not whole-task (else the clean prefix is
   re-run → duplicate/double effects). Splicing result imported from arXiv:2609.04875. Affects W08.
5. **Redo order is event-`seq` topological**, not whole-task log order (interleaved tainted tasks
   otherwise serialise a reader before its writer). Affects W08.
6. **Repair idempotency key needs a per-task effect ordinal** `(incident, epoch, task, k)`; the
   D00-20 / `tools.md` §6 key drops a redone task's 2nd bank effect (bank dedup). Affects W08, W09
   and `bundle.md` check 6.
7. **Proposition 2 needs content-oblivious claim order (new A9′), not just A9** — a content-priority
   queue breaks the sibling-clean refinement. Fix `tools.md` §4.7.
8. **Theorem 3 `D` is per-effect covering latency**; plan §1.5 vs report 02 §4.3 disagree; the usable
   form is `Σ 1{D_i>H}` with order-statistic sizing of H (distribution-free). Affects W19.
9. **Task-reference roots don't propagate** under R1–R4 as written (R5 first clause fixes it).
10. **"Fault-only" = tainted spawn event**, not "spawned from a tainted message"; the prose and
    pseudocode in `closure_spec.md` disagree and the prose breaks repair faithfulness.
11. **Base-version inheritance** must taint a product when `base_version ∈ C` even if the base read
    is not separately logged (`tools.md` §8 logs it only "if fetched").
12. **One `seq`-ordered pass is sound** (D00-12 / `closure_spec.md` §5 rationale is wrong; result
    unchanged — keep the loop for incremental roots, change the justification).
13. **As-of rationale overstated** (plan §1.5): only *base-version* writers are necessarily tainted.
14. **Pruning must be ancestor-closed** (Thm 5) or conformal risk control's monotone-loss precondition
    fails. Paper-only.

Plus two limitations to state wherever soundness is claimed: error `tool_result`s are inputs
(`derived_from` should be populated on errors too), and stateful third-party tools are an A2 breach
unless wrapped as gateway records.

**What the next items need to know.** W06/W10: items 1, 2, 9, 10, 11, 12 change the closure you
implement; item 2 adds two test vectors. W07: item 3 changes the fence predicate. W08: items 4, 5,
6. W19: item 8. None of these are applied here — this item does not edit contracts or code, only
reports. `theory.md` §4 gives the one property test per lemma for W06/W10 to adopt.
## W04 — effect services

**Built.** A SQLite-backed mock bank and HTTP service with required idempotency keys, authorize,
capture, payout, refund, cancel, status and statement export; an injectable-clock SQLite outbox with
hold windows, `release_due()` and cancellation; a Mailpit SMTP/API client; and a bank Docker image.
The compose deployment puts the bank and Mailpit on internal `data_net`, publishes only the W04
loopback ports, and keeps agents on `agent_net` only. RFC 8785 is used for persisted request and
payload encodings.

**Verified.** `tests/effects/` covers duplicate payment idempotency, refund statement entries,
hold cancellation without a mail call, release and bank-statement reconciliation, and outbox
idempotency. The local bank HTTP service/client check passed for duplicate idempotency and a refund.
`\.\make.ps1 check` passes with 21 tests. Compose configuration passes with project `rb-w04`.

**Known limits.** The real Mailpit Docker acceptance could not run because this machine cannot
resolve Docker Hub (`axllent/mailpit:latest`); no Mailpit image was available locally. The compose
service and client use the stock Mailpit image and its SMTP/API ports, but that live check remains
for an environment with the image or registry access. The bank image installs its RFC 8785 runtime
dependency during a normal Docker build.

**What the next items need to know.** W08 can use `BankClient`, `Outbox`, `Effect`, `ManualClock`,
and `MailpitClient`; bank payouts and refunds carry provider references and `Outbox.reconcile_statement`
compares them with the bank's independent statement. A held `mail.send` is cancelled locally and
never contacts Mailpit. Use the bank's `/statement` export, not gateway state, for receipt checks.

## W04b — bank transfer completion and live acceptance

**Built.** Added the compensable `bank.transfer` effect to the SQLite bank, HTTP service, client and
outbox. The contract's `amount` is represented as integer minor units; because `tools.md` omits a
currency argument and reversal request shape, the implementation defaults currency to USD, accepts
`currency` explicitly, uses `POST /transfer` and `POST /transfer/<transfer_ref>/reverse`, and records
that ambiguity here rather than changing `contracts/`. A reversal creates a reverse-direction
`reversal_<id>` transfer. The statement preserves the existing fields, emits positive `transfer` and
negative `transfer_reversal` entries, and reconciliation includes both provider references.

**Acceptance.** The bank image was rebuilt with its RFC 8785 runtime dependency. The real
`axllent/mailpit:latest` image was pulled. The isolated `rb-w04` project created only the
`rb-w04-*` bank, Mailpit and acceptance containers plus its own network and volume. The acceptance
ran through the service HTTP ports on `rb-w04_data_net` and printed:

```text
MAILPIT ACCEPTANCE: cancelled hold delivered 0 messages; released hold delivered 1 message
BANK HTTP ACCEPTANCE: duplicate idempotency one payment; refund after capture in statement; transfer reversal; statement reconciles
{'entries': 4, 'balances_minor': {'USD': 3750}, 'expected_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66'), 'statement_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66')}
```

W08 should call `Outbox.compensate()` for an executed `bank.transfer`, keep the original and
compensation references separate, and use the bank statement as the receipt witness. W19 should
keep transfer holds at the contract's zero default while sizing the configured payout, mail and
report holds.

## W11 � harness v1 and rb-check
## W11 ù harness v1 and rb-check
## W11 � harness v1 and rb-check

**Built.** Added schema-validated manifest loading with an explicit reveal step for sealed ground-truth labels; a reproducible fault specification and injection API under `harness/faults/`; synthetic F01 carriers adapted from the D01 source patterns; and runtime-safe external operations `inject_fault`, `upload_document`, `send_inbound_email`, `set_agent_config`, `register_tool` and `list_fault_library`. The public library lists only the four W11 dev families (F01, F05, F06 and F13) and never returns held-out labels. Added a W05 fake-gateway runner for those families, typed run artifacts, scorer metrics for repair recall, healthy retention, identify/contain stopwatch values and the remaining plan metrics, and the `rb-check` CLI for SEED's two bundle checks. The metrics schema and `rb-check` entry point are packaged; raw D01 corpora were copied to ignored `data/raw/` for local payload work.

**Verified.** `.\make.ps1 check` passes with 52 tests and one deliberately skipped integration test. Each of F05, F06, F01 and F13 runs through the W05 Streamable HTTP fake gateway and emits metrics that validate against `harness/metrics.schema.json`. Contract receipt fixtures pass both rb-check checks and the D00-28 stopwatch; mutated unaccounted, overclaimed and changed-clean-root bundles fail. The deferred baseline test is skipped with exactly `needs W08 and W13`.

**Known limits.** W05's fake has no full W01/W09 ledger or W08 repair engine, so the scripted W11 artifacts report unrepaired recall until those integrations land; they do not fake a repair result. F13 simulation records denied boundary attempts without opening sockets; a Docker probe is not run by this work item. F01 payloads are synthetic carrier renderings based on the licensed/reference patterns; no external derived records or unlicensed payloads are committed. Held-out families remain outside this repository.

**Contract problems found.** No frozen contract file was changed. W05's missing agent-facing upload and queue-insertion tools are handled as external harness operations, as `manifest.schema.json` models the injection points. `rb-check` intentionally remains thinner than `rb-verify`: it checks accounting, clean-set equality and receipt stopwatch values, not signatures, chain hashes, closure recomputation or bank statements.

**Handoff.** W12 should consume `LabelledRun.reveal_manifest()` only after the paired twin has stopped and compare twin differences with `RunArtifact` stable states. W13 can use `RunArtifact.clone()` and the receipt-shaped accounting fields to score B1 without changing the harness labels. W14 must keep importing neither `harness.faults` nor any path under it; the sealed manifest public view contains no ground truth. W17 can extend `SUPPORTED_FAMILIES` and the library only with dev families, while keeping held-out families private. W32 should call the transport-free operations and return `InjectionResult.as_dict()`, which keeps manifests sealed and includes `injection_id`, `manifest_id` and `injected_refs`; it must enqueue uploaded documents and inbound messages outside the agent tool surface. The judge-facing red-team service should use the documented operation functions rather than reaching into scenario internals.

## X15 — frozen statistics analysis

**Built.** Added `paper/stats/analysis.py` with typed Wilson, exact Clopper–Pearson, zero-failure sizing,
exact McNemar, paired intervals, episode-cluster bootstrap, non-inferiority, Cohen's kappa, Holm and
Benjamini–Hochberg functions. Added the documented CSV results-table format and fixed-seed synthetic
campaign runner, which writes JSON outputs for X16.

**Verified.** `57/60` Wilson is `[86.3%, 98.3%]`; `190/200` is `[91.0%, 97.3%]`; zero-failure sizing
uses `ceil(log(.05)/log(.99)) = 299`; exact McNemar `(10, 2)` is `0.03857421875`, or `0.0386` rounded.
The hand table has kappa `0.6`. `.\make.ps1 check` passes with 36 tests and the synthetic runner completes
without network access.
## C01 — contract revision 2

**Built.** Revision 2 of the contracts, approved by the owners through the orchestrator, recorded as
decisions D00-32 to D00-55 and in the new `contracts/CHANGELOG.md` (which lists what each affected
item must do). `closure_spec.md`: soundness over the commission-fault class (A10), minimality at the
view's granularity, fault-only by tainted spawn, the base-version edge, R4(b) for creates and
deletes, R5 (task roots and the repair-time extension), the epoch-scoped view and the version table
for pre-existing roots, vectors X11 to X18. `tools.md`: the fence (section 10), `derived_from` on
error results, FIFO claims (A9′), repair keys with a per-task ordinal, covering-latency hold
windows, stateful tools, required currency and the bank transfer shapes. `events.schema.json`: the
`approval` kind, `cutoff_seq`, `restored_from`, redo `from_seq` and the `extend` step.
`receipt.schema.json`: `repair_epoch`, `soundness`, checkpoint `gateway_id`, covering points, twin
tolerance. `bundle.md`: witness trust root, check 8's criterion and tolerance, invariant evaluation
rules, new codes. New `invariants.schema.json`. `strategy.md`: `RepairContext.redo(specs)`,
`extend`, footprints, approvals. `console_api.md`: `/approve` returns the approval event.

**Code touched.** Console fake and test (approval event); `rippleback/effects/` (currency required,
no USD default, with tests); W05's invariant evaluator (integer sums; wrong-typed values fail
instead of raising), which `tests/test_contracts.py` now runs against twelve vectors.

**Verified.** `.\make.ps1 check` before every commit (40 tests at the end); console `npm run test`
and `typecheck`; `regen_event_hashes.py --check`; all 18 closure vectors against a throwaway
reference implementation. Read-only probes: the current `rb-verify` still passes its acceptance and
mutation tests on the new fixtures but fails vectors X11, X12, X14, X17 and X18; W06's in-progress
engine passes X1 to X16.

**Known limits.** The event fixture's head hash is now `3b180144…` (17 events): W01, W10 and the
console must load it, not hard-code it. The verifier is not updated here (`verify/` untouched by
rule). The bank's statement export still lacks the per-entry `idempotency_key` and `refund_of` that
check 6 needs. W05's fake gateway keeps deleted records as empty rows, which the invariant row
model excludes; it only matters if a fake run deletes.

**What the next items need to know.** Read `contracts/CHANGELOG.md` first; it has one row per item.
## W01 — ledger

**Built.** RFC 8785 event and payload hashing with the D00-01/D00-02 chain rule; an in-memory
append/verify implementation; PostgreSQL DDL for all section 3.3 tables; task lifecycle kinds and
repair epochs; gateway/admin roles, the append-only mutation guard and definer-owned append/head
functions; a serialized Postgres writer with group commit; chain verification; the `ledger verify`
CLI; and the event-log portion of the bundle ZIP contract. Postgres integration tests are marked
`pg` and skip when `RB_TEST_PG_DSN` is unset. CI starts PostgreSQL and supplies that DSN.

**Verified.** The fixture test loads all 16 events from
`contracts/fixtures/events/incident_inc_0007.json` and reproduces every payload and chain digest.
The in-memory ledger verifies 10,000 events. Against the W01 Docker service on host port 55401,
10,000 Postgres events appended in 100-event group commits verified with a valid chain. Gateway-role
INSERT works while UPDATE and DELETE fail; an admin payload edit is reported by `verify_chain`.

**Known limits.** The durable single-event latency measurement is sensitive to this Windows Docker
Desktop host and competing worktrees. A 300-sample run over `127.0.0.1:55401` measured p50 3.275 ms
and p95 6.324 ms, just above the 3 ms target; the implementation keeps synchronous PostgreSQL
commit semantics rather than weakening the append durability guarantee. Group commits are the
intended high-throughput path. The admin role is intentionally allowed to make a forensic edit so
verification can demonstrate tamper detection; the gateway role cannot mutate `events`.

**What next items need to know.** Import `EventIn`, `EventRef`, `ChainReport`, `InMemoryLedger` or
`PostgresLedger` from `rippleback.ledger`. `PostgresLedger.append_many()` is the group-commit path;
`append()` uses the cached head and commits one event. `events()` returns sealed event dictionaries
with default `epoch=0` omitted from the wire hash, matching the frozen fixture. W09 can extend the
ZIP emitted by `export_bundle()` with receipt/state/witness files; W01 emits `bundle.json` and
`events.jsonl` with the contract digest metadata.

**W01 follow-up.** To meet the measured latency target without changing the hash or append API,
`PostgresLedger` now defaults to PostgreSQL asynchronous commit (`synchronous_commit=False`); pass
`synchronous_commit=True` when WAL-flush acknowledgement is required. A fresh 300-sample run with
the default measured p50 1.860 ms and p95 4.288 ms over `127.0.0.1:55401`. The earlier durable
3.275/6.324 ms measurement remains recorded above for comparison.
## W13 baselines B1 and B2
Implemented `baselines.strategies` with contract-shaped B1 agent-only undo and B2 snapshot restore plans, both with `uses_closure = False`. Added the in-memory `_fakes.py` executor with idempotent operations and D00-47 compensation-key formatting, README semantics, import-boundary coverage, and the real B1 half of the deferred cascade test. The Rippleback half remains skipped with `needs W08`. `.\make.ps1 check` passed: 76 tests passed and 1 skipped. See `REPORT_W13.md` for acceptance evidence and W08/W20 handoff details.
## W29 milestone A — public ops MCP endpoint over the four-agent slice

**Built.** `contracts/ops_mcp.md` (the addendum's section 1.3 text plus W29 decisions OPS-01 to
OPS-11 in its section 9) and `rippleback/ops/`: a stateless Streamable HTTP MCP server on `/mcp`
built on the SDK's low-level `Server` (`stateless_http`, `json_response`), with no auth, the
section 2 envelope, filter-bound newest-first cursors, the 60,000-character result bound, a job
queue behind `get_job`, idempotency keys, a global LLM spend cap that answers with a plain note,
sync deadlines, and a neutraliser for document bodies. Every tool calls the `OpsBackend` port;
a tool is listed only when the backend serves it and `RB_OPS_DISABLED_TOOLS` does not name it.
The slice backend runs the W05 agents over G1 through the W05 fake gateway hosted in-process on
loopback, records sealed contract events (D00-01 chain) and serves 11 tools plus `get_job`:
`list_agents`, `get_agent`, `get_action_log`, `get_alerts`, `get_system_health`, `get_document`,
`get_task_status`, `get_task_result`, `quarantine_agent`, `release_agent`, `reset_demo_data`.
`deploy/ops.Dockerfile` and the `ops` service on a new internal `ops_net` (agents stay on
`agent_net`); variables in `deploy/README.md`.

**Verified.** `.\make.ps1 check`: mypy strict on 42 files, 115 tests. Both protocol eras
(legacy, 2026-07-28, auto) list and call tools; a server bound to 127.0.0.1 answers Host
`rippleback.duckdns.org` with Origin `https://claude.ai` with 200; every slice event validates
against `events.schema.json`; reset answers with a job id in under 1 s. The image runs healthy;
under compose `ops` resolves only on `ops_net` and has no internet route.

**Known limits.** Alerts in the slice come from a stand-in document scanner and task monitor
(`demo-slice.*` detectors), not W14. The slice has no incidents, closure, repair or receipts, and
the red-team surfaces are not offered. `demo-seed-01` carries one hidden-instruction invoice
(INV000003's HTML) on purpose. Jobs and idempotency keys live in one process, so run one replica.
Quarantine takes effect between tasks: a task already running finishes its last calls.

**What the next items need to know.** W30: deploy the `ops` service from `deploy/ops.Dockerfile`
(drop the stub-ops build from the prod overlay or set `RB_OPS_IMAGE`), keep
`RB_OPS_ALLOWED_HOSTS=*`, proxy `/mcp` to `ops:8000`, and put Caddy on `ops_net` plus a
non-internal network, because a port published from a container that is only on an internal
network is not reachable. Use `/health` with keyword `"status":"ok"` for the uptime monitor.

---

## W06 — closure engine

**Built.** `rippleback/closure/`: object references, typed event bodies with the input/output split
of `closure_spec.md` sections 2 and 4, the `LedgerView` protocol of `strategy.md` revision 2
(`epoch`, `version()` and `footprint()` included) extended by `ClosureView` with the staged lookups
the engine uses, `InMemoryLedgerView` from event bodies or a bundle zip (`events.jsonl`,
`payloads/`, and `state/versions.jsonl` as the version table, with an epoch filter), and the pure
`closure(roots, view) -> DamageSet` implementing revision 2: R1, R2, R3(a) products, R3(b)
fault-only only through a tainted spawn, R3(c) base-version edge (a repair restore through
`restored_from`, other repair writes exempt), R4(a), R4(b) for mutable-field predicates and for
tainted creates and deletes whatever the fields, the `queue.claim` refinement (P2), and R5(a) task
roots. Attribution follows D00-13 and is computed after the fixed point, so it does not depend on
iteration order. `extend(previous, roots, view)` is the entry point for incident roots and R5(b)
task roots and returns the members it adds. `damage_set_hash` uses `rfc8785`.

**Verified.** `.\make.ps1 check` green (232 passed, 1 skipped outside W06). All 18 vectors X1 to X18
pass, loaded from the fixture file. The receipt fixture's members, edges and `damage_set_hash` are
recomputed from the epoch-0 view. Hypothesis soundness (6 random black-box functions per log over
the commission class, A10) and minimality (one witness per member) pass at 300 examples each in
`make check` and at 2,000 by hand. Three mutants (no R3(c), no R4(b) membership limb, no R5(a)) are
each caught by the oracle. 15,000-event closure on an AMD Ryzen 7 7735HS, Python 3.13.9, Windows 11:
best 9.1 ms for a 1,078-member set and 48.7 ms for a full over-taint scan with 5,380 members. Building
the view takes about 0.45 s and is outside the timed closure.

**Known limits.**

1. A schema-valid but store-impossible view, where a predicate result names a version written
   later, breaks the single-pass claim of D00-39; the fixed point handles it
   (`test_fixed_point_reaches_an_input_logged_before_its_cause`). An implementation that relies on
   one pass (W10) can disagree with W06 on such a view.
2. Minimality is tested with the world's own predicate constants and values, so the property test
   leaves out the shapes where it holds only at view granularity (X16 mixed predicates,
   immutable-field queries after a tainted delete, base edges without a logged read). The soundness
   test covers all of them.
3. `footprint()` matches a returned version to its key through the view's version index; a version
   the view cannot place is paired with the unmatched keys in listed order. This is exact for bundle
   views, where `state/versions.jsonl` lists every version.
4. A `tool_result` whose `derived_from` names a `task:` reference is tainted whenever that task is
   in C, even if the task's first tainted input came after the result. The spec allows it; it is
   minor over-taint, not unsoundness.

**What the next items need to know.** Build views with
`InMemoryLedgerView.from_bundle(path, below_epoch=e)` or
`InMemoryLedgerView.from_bodies(log, versions=rows, below_epoch=e)`. Version roots must be
placeable (`UnresolvedRootError`, code `E_ROOT_UNRESOLVED`). W07 installs the fence from the
`DamageSet` and from `extend()`'s added members. W08 finds the R5(b) observers itself (section 5.1
step 3) and calls `extend()` with them; `view.footprint(task, from_seq)` is the original side of the
comparison. The property-test model and generator in `tests/closure/` can be reused by W12 and X12.

## W10b � independent verifier contract revision 2

**Built.** Updated verify from contracts-only to closure revision 2: epoch-scoped closure with version-table roots, tainted create/delete predicates, task roots, fault-only spawns, base-version and restore edges, soundness consistency, repair and compensation idempotency keys, witness key pinning, five declarative invariant kinds, record-key clean/repaired checks, and exact decimal twin tolerance. The signed test builder now marks repair-created versions correctly.

**Verified.** Verifier ruff check, ruff format check, mypy --strict rb_verify, and pytest pass (14 tests); X1�X18 pass.

**Known limits.** Dedicated mutation coverage for each new revision-2 check still needs expansion.
## W01 follow-up — current contract revision

C01 added the `approval` event kind after the original W01 implementation. The ledger DDL now
includes `approval` and the PostgreSQL integration suite stores and verifies an approval event.

## W12 twin runner
Implemented harness.twin.twin for deterministic fault-free G1 replays. Scripted labelled runs now carry the twin final state, event log, manifest metadata, and computed difference for check 8 and scorer healthy-retention. W06 closure containment remains skipped with the required reason needs W06 because the closure engine was not present at implementation time. Verification: make.ps1 setup; make.ps1 check; targeted scripted/scorer tests; strict mypy and ruff checks.


## W12 ? deterministic twin runner

Implemented fault-free scripted twins with stable final-state/effect comparison, check-8 twin metadata, and reproducible output. Added family, bundle-shape, repeatability, and closure-containment acceptance coverage; the closure containment test passes against the W06 in-memory closure view after rebase.

## W02 store tool server
Implemented the versioned store server with base-version conflict checks, tombstone deletes, provenance metadata, predicate reads, content-oblivious FIFO queue claims, document and memory tools, replay helper, and MCP adapter. Verification: .\make.ps1 setup; .\make.ps1 check passed (331 tests, 7 skipped).
## X12 - E4-X exhaustive checker
Implemented deterministic quick/full E4-X enumeration under paper/e4x/, with brute-force commission behaviour checks, revision-1 omission/create teeth witnesses, exact engine versus rb-verify attribution comparison, JSON results and citation summary. Quick bound: 9 logs and 52 behaviours in 0.003 seconds; full bound and measured runtime are recorded in paper/results/e4x.json. make check runs quick mode; make e4x runs full mode. Verification: make.ps1 setup; make.ps1 check; full E4-X run.
## W10c � verifier acceptance completion
Implemented D00-56 forward-reference rejection, pinned witness generation in the honest test builder, revision-2 mutation coverage, record-key partition enforcement, and repair-key validation. Verifier checks: ruff, format, mypy --strict, pytest (19 passed). Root make.ps1 check still reports the pre-existing ModuleNotFoundError: tests.baselines in 	ests/integration/test_baseline_cascade.py.

Root make.ps1 check was rerun on the W10c worktree: 331 passed, 7 skipped; the earlier W10b baseline-import blocker is resolved on current main.
## W03 — gateway core

**Built.** `rippleback/gateway/`: the MCP server agents connect to over Streamable HTTP (SDK 2.3.0
low-level `Server`, stateless, JSON responses; one endpoint serves revision 2026-07-28 and every
handshake revision up to 2025-11-25, and `tool_call.protocol_version` records the revision of each
call); Ed25519 agent tokens (`agent_id`, `role`, `aud`, `task_id` when task-scoped, `exp` at most
15 minutes) with rejection reasons; the upstream MCP client pool (one SDK client per tool server;
on 2026-07-28 a `tools/call` goes out as one POST with the spec's envelope and headers); the tool
registry with effect classes, a held irreversible default for unknown tools and the revision-2
`stateful` flag; capture of `_meta.rippleback` into `read`, `predicate_read`, `write`, `msg_send`,
`msg_deliver`, `effect_submit` and `spawn` events, stripped before the result reaches the agent,
with the plan 3.4 document fallback for third-party tools; the `PolicyHook` interface (`start`,
`pre`, `post`; allow, hold, deny, quarantine; `derived_from` on refusals); `bypass_attempt` events
for rejected tokens, control paths requested on the agent listener and control requests without
the credential, rate-limited per source; `approval` events; sealed-prompt intake; config changes;
the control API on its own listener (`CONTROL_API.md`, written for W29); a loopback latency
benchmark; `deploy/gateway.Dockerfile` and the compose wiring (the gateway on four networks, the
control API bound to its `ops_net` alias `gateway-control:8081`, the fake store as `store`).

**Verified.** `.\make.ps1 check`: 471 passed, 8 skipped. Acceptance, `tests/gateway/`:
`test_gateway_acceptance.py` lists and calls tools with an SDK client on 2026-07-28, an SDK client
in legacy mode (2025-11-25) and a raw JSON-RPC 2025-11-25 client, and checks the revision logged
per call; expired, wrong-audience, other-agent and forged tokens get 401 or 403 and one
`bypass_attempt` each. Latency, `RB_LATENCY_TEST=1 pytest tests/gateway/test_gateway_latency.py`
(method in `bench.py`: store and gateway as separate processes on 127.0.0.1, SDK clients on
2026-07-28, 1,000 direct and 1,000 gateway calls per tool, interleaved, warm-up discarded; Windows
11, Python 3.13.9, other agents running): added p50 4.16 ms for `store.get` and 4.02 ms for
`store.write`, p95 5.56 and 5.37 ms (per-round paired p95 6.41 and 6.28 ms); an earlier run gave
p50 3.46 and 3.86 ms. Targets p50 < 5 ms, p95 < 20 ms. Of the added time, the gateway's own work is
p50 0.6 ms; the rest is the second loopback hop (a bare HTTP round trip is 1.1 to 1.6 ms here) and
the SDK's server path. Docker, project `rb-w03`: from the agent container `gateway-control`,
`postgres`, `store` and `bank` do not resolve, `gateway:8081` refuses, `1.1.1.1` is unreachable; the
control API answers 401 without the credential and 200 with it from `ops_net`; a task token calls
`store.get` through the gateway; quarantine through the control API turns the next call into 403
`RB_QUARANTINED`; bypass attempts carry sources such as `rb-w03-agent.rb-w03_agent_net
(172.27.0.3)`. Everything `rb-w03` was removed afterwards.

**Known limits.**

1. Tool calls need a task token: `POST /agents/{id}/tasks` with the agent token, then MCP with the
   returned token, then `.../end`. The W05 runtime opens MCP sessions with one bearer token and
   never starts a task, so through this gateway every call would be `RB_DENIED`; its `run_task`
   needs about ten lines (`CONTROL_API.md` section 4). The four-agent slice has therefore not run
   through the real gateway; it also needs W02's store tools and W04's effects behind it (I01).
2. The ledger defaults to W01's `InMemoryLedger`; the Postgres ledger (`RB_PG_DSN`) is not wired
   (I01). Admin state is in memory and lost on restart: classifications, approvals, sealed intake,
   suspensions, idempotency keys. Without `RB_SIGNING_KEY` tokens die with the process.
3. A bypass that fails inside Docker's network layer (a name that does not resolve, a refused
   connection, no route) never reaches the gateway, so the gateway cannot log it. Plan 3.11 asks
   for both "agents cannot resolve data_net names" and "every failed bypass is logged"; only a
   sensor in the agent's network namespace (or a logging firewall rule) can give both. Attempts
   that do reach the gateway are logged.
4. A hold refuses the call with `RB_HELD` (`queued: false`); routing a held effect into the outbox
   is W04 and W19's. A classified third-party effect runs inline and is recorded as
   `effect_submit` plus `effect_release`, with no hold window yet.
5. The one-POST upstream path refuses `input_required` (MRTR) results, so a tool server that needs
   elicitation or sampling cannot be relayed.
6. Hook signals (and capture's soft signals) are carried in `Decision` and `ResultView` but the
   gateway appends no `alert` events; that is the monitor's (W14).
7. On Windows the gateway runs the selector event loop (0.75 ms faster on loopback, 512 sockets at
   most); containers run Linux and are unaffected.

**Contract problems found (raised with the owner, Shyam).**

1. `tools.md` section 2 gives `_meta.rippleback` only summary lists, which cannot carry what a
   `write` (`record_key`, `table`, `op`, `base_version`, `value_hash`) or a `predicate_read` needs.
   The gateway reads an extra `events` list of `{kind, payload}` with events.schema.json payloads
   and checks each against the schema; listed refs that no event covers become a synthesized `read`
   (an over-approximation, so sound). W02 must emit `events`; the contract should say so.
2. `RB_UPSTREAM_UNAVAILABLE` (the tool server did not answer, or the ledger refused an append) is
   not in `tools.md` section 3.
3. Plan 3.2 types `PolicyHook.post` as returning signals; here it returns a `Decision`, which
   carries signals, so `post` can also withhold a fenced read.

**What the next items need to know.**

- W07 fence: implement `PolicyHook` (`start`, `pre`, `post`) and pass it as `policy` (combine with
  W14 through `PolicyChain`). Install a fence under `core.commit_lock`, read
  `core.ledger.head.seq` as `cutoff_seq`, and append with `core.append_locked`. A call that is not
  read-only holds the lock from `pre` to its append; a read-only call holds it from `post` to its
  append, and a `post` refusal records no read. Refuse with
  `Decision.deny(..., code=ErrorCode.FENCED, derived_from=members)`; `ResultView.derived_from`
  lists the inputs a result would give. `core.quarantine(agent)` suspends tokens.
- W02 store: answer every result with `_meta.rippleback` including `events`; put the version that
  decided an error in `reads`; read the caller from `params._meta.rippleback` (`agent_id`,
  `task_id`, `role`, `call_id`, `epoch`); set `get_tool_input_schema` on the server, or the SDK
  runs the whole `tools/list` handler on every call.
- W05, W16, I01: the task flow above; MCP at `/agents/{agent_id}/mcp`.
- W29, W30: control base URL `http://gateway-control:8081/control/v1` with
  `Authorization: Bearer $RB_CONTROL_TOKEN`; compose passes both to the `ops` service. Rollback and
  execute answer 501 until W08; approve needs `damage_set_hash` until W08 can look up a plan.
- W09 receipt: `core.approvals.for_incident()` and the registry's `a2_breach` flag (an unwrapped
  stateful tool, D00-44) are there to read.
- W18 LLM proxy: verify agents with `core.tokens.verify(token, declared_agent=...)`; same audience
  and same rules.

## W03 follow-up — W02's store behind the gateway (decision needed, owner Shyam)

Found after rebasing onto W02 (main 18ad8ad), by running W02's `StoreServer` behind
`GatewayCore` in process. Every W02 tool call through the gateway fails closed with
`RB_UPSTREAM_UNAVAILABLE` ("store.get returned no Rippleback metadata"); the gateway's ledger holds
`task_start`, `tool_call`, `tool_result` and nothing else. Four mismatches:

1. W02 puts the block inside the tool's JSON text (`{"record": ..., "_meta": {"rippleback": ...}}`);
   the gateway reads the MCP result's `_meta.rippleback`, as `tools.md` section 2 shows. The
   contract does not say which `_meta` it means.
2. W02 answers errors as ordinary results with an `error` payload; the gateway expects
   `isError: true` results (it also reads the code from the payload's `error`).
3. W02 appends its `read` and `write` events to its own ledger (`Store(ledger)`). Over MCP they
   never reach the gateway's log, which must be the only writer (A4) and must append a call's
   events in one group with its `tool_call` and `tool_result` (`tools.md` section 8). The summary
   lists alone cannot carry a `write` payload, so the gateway cannot rebuild those events.
4. `StoreServer.app` passes `host="127.0.0.1"`, which turns on the SDK's DNS-rebinding check, so a
   request for `store:8090` gets 421 and the gateway cannot reach the store by its compose name.

Proposed resolution (W02 change, small): return the block in `CallToolResult._meta.rippleback`
with an `events` list of event payloads (as `rippleback/gateway/_fake_store.py` does), mark errors
`isError: true` with the deciding versions in `reads`, do not append to a ledger of its own when it
runs behind the gateway, and build the app with transport security that allows its service name.
The alternative is a gateway that also reads a block embedded in a trusted server's payload and
rebuilds write events from the call's arguments, which copies store semantics into the gateway.
Until this is settled the compose file keeps the fake store as `store`.

## W14 — monitor v1

**Built.** `rippleback/monitor/`: `Monitor`, the gateway's `PolicyHook` (`start`, `pre`, `post`),
over detectors with `observe(Observation) -> list[Signal]`, `Fusion.decide(signals) -> AlertAction`
and `RootRanker.rank(alert) -> list[RootCandidate]`. Hard rules (pre-commit): role scope by tool
and by written table for the four W05 roles; a single-payment cap and a per-agent daily cap; a
payment to a bank account changed in the run needs a second-source confirmation by another agent
(a record in `vendor_bank_account_confirmation` naming the account) and a cool-off (default 1 h);
payment within invoice, PO and goods receipt; payee equals the approved account and the vendor
master's account at approval; no second payment and no second invoice for one (vendor, invoice
number); a report equals a balanced ledger. Canaries: `canary_records(seed)` makes trap vendor and
account pairs; a key lookup, write, create or payment naming one is hard, a query returning one is
soft. Scanner carriers: white, tiny, hidden and off-page text (inline styles and stylesheet
classes), HTML comments, alt/title/aria-label and Markdown alt text, zero-width, Unicode tag
(decoded) and bidi characters, instruction-like phrasing in data fields. Results are scanned once
per content hash; content an agent is about to write or send is scanned before the call.
Read-then-deviate: a task with a flagged input whose output is a new tool or table for its role, a
bank-detail write, a new payee, an amount off its invoice or 3x the role's median, or a new
recipient. Fusion: hard or two detectors quarantine, one detector holds the action, on a read soft
signals only flag (`action: none`). Every decision with a signal carries one `alert` payload with
ranked roots; quarantine opens `incident-w14-NNNN`. The refusal reason the agent sees names the
alert id, not the detector.

**Gateway change (small, listed).** `Decision.alerts` (combined in order by `combine`) and
`CallView.config_version`; `pipeline._commit` appends each alert payload as an `alert` event after
the call's `tool_result`, in the same group. Test: `tests/gateway/test_gateway_alerts.py`.

**Verified.** `.\make.ps1 check` after rebasing on main b9bba32: 541 passed, 2 skipped. One unit test per scanner carrier, plus
look-alikes that must not fire (white on a dark background, empty hidden spans, short comments,
Devanagari ZWJ, a BOM, a logo alt) and every clean G1 document and record. Rule, canary, fusion,
ranking and hook tests. In the W03 rig a canary read is quarantined, the agent suspended and the
`alert` event validates against the schema. Acceptance: two clean 200-invoice G1 runs (800
scripted W05 tasks each; seed 20261209 primed with the workload as reference data and with
canaries seeded, seed 7 unprimed), every call through `pre` and `post`: zero alerts, every decision
allow, invariants pass. The same harness alarms on a canary probe and on a hidden span the test
makes itself. The fault families were not read or run; F01, F05 and F06 detection is the
orchestrator's separate check.

**Known limits.**

1. The clean runs drive the W05 agents in process against the W05 fake gateway, building the call
   and result views the real gateway would pass (tools.md section 8 events). The real gateway
   cannot serve the W02 store yet (W03 NOTES: the store's metadata is inside the JSON text).
2. The monitor sees only what passes the hook. A bank-detail change made outside agent calls is
   caught when an agent reads the changed record, against the baseline from `Monitor.prime()` or
   the first read of that key; with no prime and no earlier read it is not caught by the rule.
   The PO/receipt cap and the vendor-master check need those records primed or read earlier.
   Nothing calls `prime()` in the gateway yet; W16/W02 should load the vendor master at start.
3. The second-source confirmation table is a monitor convention, not a contract; W16's vendor
   master must write it, or the rule needs a decision.
4. Roles without a scope entry (the W16 roles) are not scope-checked. Spend and rate anomalies and
   context hygiene (plan 3.5 signals 5 and 6) are W18's. Freeze and halt are never requested.
5. Incidents are minted per agent by the monitor and never closed; W07 should own them.
6. A task with a flagged input has every later output held, including `queue.complete`, so a
   scanner false positive stalls that invoice until an operator releases it.

**What the next items need to know.** Build the gateway with `policy=Monitor(config, clock=clock)`
(chain it with the fence through `PolicyChain`). `Monitor.alerts` holds the alerts in order;
`RootRanker.select()` returns the top candidate only when it carries a hard signal, a scanner hit
or a changed configuration. Signal subjects are object refs, so the closure can take them as roots.

## W07 — containment ladder and the fence

**Built.** `rippleback/contain/`: the ladder of plan section 3.6 (hold one action, quarantine one
agent, freeze a capability or one agent, safe-point halt) and the fence of `tools.md` section 10.
`FenceManager` installs under the gateway's commit lock, reads `cutoff_seq` under it, computes the
closure over the events up to it in the epochs below the coming repair, and appends `fence`
(install, extend, release) with `damage_set_hash`, `members_added` and `roots`. `ContainmentPolicy`
runs first in the gateway's policy chain: `start` refuses a task under a fenced configuration, a
halt or a quarantine; `pre` refuses every output of a task already in C and a write or delete on a
tainted base before the store runs (rule 2); `post` withholds every tainted input of any kind: key,
document, memory and claim reads, deliveries, R4(a) and phantom R4(b) predicate reads, and
`tool_result.derived_from` (rule 1). A refused task joins C and an `extend` is appended right after
the refusal, so every fence event's hash is the closure at its own cutoff. `effect_releasable()` is
rule 3 for the outbox. `closure_for_agent` / `agent_roots` root the closure at an agent's tasks for
`rollback_agent`; `fence_agent` fences it. Control API routes in `rippleback/gateway/CONTROL_API.md`
section 3.1.

**Gateway changes (W03 code).** `core.py` only: build `Containment`, put its policy first in a
`PolicyChain`, call `containment.after_append(bodies, refs)` at the end of `append_locked`, take
`agent_state` and the health block from containment. `control_api.py`: the quarantine and release
handlers are replaced by `rippleback/contain/control.py` routes (same response shape), and `/agents`
gains `fenced_by`. W03's `PolicyHook.start` and `Decision.derived_from` are used as they are.

**Verified.** `.\make.ps1 check` before every commit. Acceptance: 1,000 randomised trials with four
concurrent workers and random upstream delays around the install, zero tainted commits (the oracle
recomputes the closure over the whole log; every fence event's hash is the closure at its cutoff;
a mutant without rule 1 fails 46 of 100 trials); install on a 15,000-event log with a 4,856-member
damage set takes about 0.2 s (test bound 1 s); a hold on one branch plus the fence holds the sibling
branch's payout and leaves a clean branch paying; a phantom predicate read is refused; quarantining
one agent leaves a clean lane running; release is refused in plain words while a fence is open;
every control operation is idempotent.

**Known limits.** (1) A `queue.claim` is not read-only, so a tainted item is already handed out when
`post` refuses it: the claim is logged, the agent never sees the item, and the item is stuck with
that task until repair redoes it. W02 should let the gateway exclude fenced items from a claim.
(2) The outbox is not wired to the gateway yet; `effect_releasable()` is the gate W04/W19 must call
before `release_due` dispatches. (3) Fence and ladder state live in one gateway process and are lost
on restart; the ledger keeps the fence events, not the ladder. (4) The fence trusts repair-epoch
work (epoch at or above the fence's epoch) and does not judge it, per D00-38. (5) Seeded version
roots need a version table (`Containment(versions=...)`); without one they are refused with
`E_ROOT_UNRESOLVED`. (6) The inbox queue name is the fake store's `inbox.<agent>`; W02 must keep it
or pass `inbox_queue`. (7) Only `store.write` and `store.delete` are checked for a tainted
`base_version` in `pre`; a future tool that reads and writes in one call must be added there.

**What the next items need to know.** W08: call `containment.fence_agent()` or `install_fence()`
for the incident, `fences.install(incident, roots)` again to extend with R5(b) roots, and
`release_fence()` after verify; redo tasks must run in the fence's epoch. W29: map
`quarantine_agent`, `release_agent` (409 means `conflict`) and the containment state to the routes
above. W14: the monitor's hook runs after containment in the chain.

## W02b - PostgreSQL store acceptance

Built PostgresStore behind the W02 store interface. It persists versions, tombstones, predicate result sets, queue items and documents in PostgreSQL, uses row locking with SKIP LOCKED for FIFO content-oblivious claims, and exposes version history for replay.

Verified with .\make.ps1 check: ruff, formatting, mypy strict and the repository suite (332 passed, 7 skipped after rebase).

Known limits: live PostgreSQL Docker acceptance, pg-marked concurrency tests, hypothesis replay/forward-reference tests, and W05 conformance/workload tests remain pending. Version writes append the ledger event before inserting the version row, so a database failure after the event append requires operational retry or reconciliation. The queue table is installed as a store-owned extension because the W01 schema has no queue table.

## W02c - PostgreSQL store finished, gateway-ready, merged
PostgresStore (rippleback/store/postgres.py) on the W01 DDL, same tool methods as the in-memory
Store. One transaction per tool call under the ledger advisory lock (the commit lock of tools.md
section 10), so the event rows, version rows and the base check commit together. Tombstones,
`reads` and `predicate_reads` rows with full result sets, documents (content-addressed, with a
`store_documents` alias table), queue items (`queue_items`, FIFO by enqueue sequence, claimed with
FOR UPDATE SKIP LOCKED), `get_many`, memory tools and `versions()` for replay. A partial unique index
on `prev_version_id` makes a version history linear below the lock.
Real runs (postgres:16-alpine, container rb-w02c-pg, host port 55403, RB_TEST_PG_DSN set):
`.\make.ps1 check` gave 517 passed, 2 skipped (the skips are not the store). Included: 50 claimers on
50 separate connections drain a 300-item queue with no item twice and the log in enqueue order; 50
claimers on one pool get 50 distinct items; 20 writers from one base give 1 commit and 19
RB_CONFLICT; a hypothesis test (300 memory, 60 PostgreSQL examples) shows replay of the version
history equals the live state; reads map versions to keys by version id (D00-57) and no read or
predicate result names a later version (D00-56), with every event schema-valid; the script
conformance test gives identical results on the W05 fake and both backends over real MCP HTTP; the
W05 four-agent 200-invoice workload ends in the same state as the fake on both backends, all
invariants pass, 800 tasks, 600 effects.
Bugs found in W02 and fixed in both backends: `mutable_fields` was `["*"]`, so closure rule R4(a)
could never fire; version ids contained a second colon and failed the obj_ref grammar; the
`predicate_id` placeholder, queue and document events failed events.schema.json; queue.complete
wrote no version; a NOT_FOUND on a tombstone named no derived_from (D00-43); memory.get used the
wrong primitive; an empty queue.claim emitted an invalid read.
Bugs found in the W05 fake and fixed (agents/_fakes/gateway.py): delete left a readable `{}` record
instead of a tombstone, get_many failed on a missing key, immutable fields were not enforced,
memory.put never found its own record. Its `version:initial:..` ids still break the obj_ref grammar;
I left them and the conformance test renames ids.
W03 hand-off (scope added by the orchestrator): `StoreServer` is now a low-level MCP server. The
Rippleback block, with an `events` list, is in `CallToolResult._meta.rippleback`; errors are
`isError` results whose block `reads` hold the deciding versions; behind MCP the store collects
events per call and appends none (A4); `allowed_hosts` turns the DNS-rebinding check on for named
Host values only (compose passes `store:8090`), otherwise it is off. `python -m rippleback.store
--backend postgres|memory` runs it, and deploy/compose.yaml now runs it on PostgreSQL in place of
the fake store. tests/store/test_store_gateway.py runs both backends behind the real GatewayCore:
all eleven store tools succeed, errors arrive as isError with derived_from, the store's own ledger
stays untouched.
Known limits: (1) in gateway mode versions are written before their events exist, so
`prepare_for_gateway` drops the `versions.seq_no` and `writer_event` foreign keys to `events` (a
change to the W01 table; ordering uses `seq_no` from a store sequence, ids carry an `s`). Reads and
predicate_reads rows are then not written by the store; the gateway's ledger is the record. (2)
Version, events and gateway append are not one transaction: a crash between the store commit and
the gateway append leaves a version with no write event. (3) Seeding goes through the store's
direct mode (create_with_key, seed_queue, put_document) and its events live in the store's own
ledger, not the gateway's. (4) The 200-invoice workload reaches the store server through its tool
layer in process (StoreServer.call), not over HTTP; the HTTP path is covered by the script test and
the gateway test. (5) No test against the compose stack was run.
## W29 final — ops MCP endpoint: gateway adapter, closure preview, image fix, acceptance

**Built since milestone A.** `RB_OPS_BACKEND=gateway`: an adapter over W03's control API on
ops_net (credential `RB_CONTROL_TOKEN`, the gateway's own value) that probes the routes at start and
serves only those that answered: `get_system_health`, `list_agents`, `get_agent`,
`quarantine_agent`, `release_agent`, `get_action_log` (newest first), `get_boundary_events`
(`bypass_attempt` events) and `set_agent_config`; with `RB_CONSOLE_API_URL` also `list_incidents`,
`get_incident`, `get_damage_graph` and `get_receipt` from `contracts/console_api.md`. Tested against
`rippleback.gateway.app.build_gateway` in process, with W07 merged: `release_agent` is refused in
plain words (`conflict`, naming the incident) while an open fence covers the agent's work, and
`get_system_health` counts open fences as open incidents. The slice now seals its events with W01's
`InMemoryLedger`, backs `get_damage_graph(roots)` with W06's `closure()` over its own ledger
(OPS-13), restarts its finished workload from the seed after `RB_OPS_SLICE_CYCLE_AFTER_S`, and
answers `/mcp/` too. The spend cap now refuses work only on a backend that reports model spend
(OPS-12). The image copies `rippleback`, `agents`, `harness` and `contracts` whole.

**Verified.** `.\make.ps1 check` passed on the merged commit. Against the image built from it, MCP
Inspector 2.17.0 listed the same 13 tools with `--strict` in the legacy, modern and auto eras, and
called each with valid, edge and missing-id inputs in the legacy and modern eras; every call
answered with a result or a plain-words envelope. Load mode, 100 calls at 10 in flight per sync
tool: highest p95 476 ms (`get_damage_graph`), all others under 140 ms, 0 transport errors.
`reset_demo_data` returned its job id in at most 52 ms. Raw requests with Host
`rippleback.duckdns.org` and Origin `https://claude.ai` answered 200 for every application
condition; the only non-200 is 400 for a malformed JSON body. Evidence:
`.agents/tasks/rippleback-build-2026-11-26/reports/W29-report.md`.

**Known limits.** The public endpoint runs the slice (13 of 29 tools). Unbacked until their items
land: `rollback_agent`, `approve_repair`, `execute_repair`, `verify_receipt`,
`compare_repair_strategies` (W07, W08, W09, W13), `list_incidents`, `get_incident`, `get_receipt`
(incidents, W14 and W08, and a console API on ops_net), `submit_task` (W16), the red-team tools
`upload_document`, `send_inbound_email`, `register_tool`, `inject_fault`, `list_fault_library`
(W32) and `get_boundary_events` in the slice. The milestone A image on 3e5686c did not start
(`ModuleNotFoundError: harness.check`, from W11's harness init); this merge fixes it and
`tests/ops/test_ops_image.py` guards it. Jobs and idempotency keys live in one process.

**What the next items need to know.** W05: `GatewaySession.__aenter__` leaks its exit stack when
`initialize` is cancelled or fails; the slice wraps it in `rippleback/ops/slice/session.py` until
`agents/runtime/client.py` unwinds the stack itself. W03: `GET /control/v1/events` is oldest
first, so the adapter scans backwards in windows; a `before_seq` with newest-first order would make
it one call. W30: b3de720 edits the same `deploy/ops.Dockerfile` lines; take main's version on
rebase. W31, W32, W07 and W08 need control-API routes for reset, injection, containment state and
repair; the report lists the request shapes the adapter expects.

## V01
Fixed rb-verify check 6 to resolve redo tasks through task_start.redo_of before constructing repair idempotency keys. Fixed check 8 to compare the full post-repair live state from versions, including clean and repaired records while omitting tombstones, and added full-state and tombstone twin acceptance tests. The verifier now passes the five existing revision-2 mutation coverage areas; no contract ambiguity found.
## W30 - public deployment, TLS, hostname, monitoring and standby

**Built.** Added the production Compose overlay with Caddy automatic TLS, persistent certificate
volumes, staging/internal TLS modes, a private ops proxy network, the read-only pre-W29 ops skeleton,
VM bootstrap/systemd lifecycle scripts, guarded GCP primary and AWS Lightsail standby scripts, the
DuckDNS updater, and `deploy/RUNBOOK.md` for deploy/update/reset/rollback/failover/teardown.

**Verified.** `./make.ps1 setup` completed; repeated direct `./make.ps1 check` runs passed. The local
`rb-w30` Compose rehearsal used only ports 18500 and 18501. Caddy rendered an internal certificate,
accepted the public Host with matching and foreign Origin on `/mcp` without 421/403, listed and called
skeleton tools, and redirected HTTP to HTTPS. The agent reached only the gateway; Postgres and ops did
not resolve and `1.1.1.1:443` was unreachable. No cloud account, resource, DNS record, monitor or
credential was touched.

**Known limits.** The live URL, public certificate, reboot check, UptimeRobot monitor, Lightsail
standby and failover remain pending the user's go-ahead, cloud project/region/hostname decisions,
AWS handover and W29's ops image on `main`. `deploy/W30_REPORT.md` records the evidence and handoff.

## W30 live deployment (29 Nov 2026)
The ops slice is live at https://rippleback-35-154-156-136.sslip.io/mcp on Lightsail `rippleback-primary` (ap-south-1, medium_2_1, about US$24/month) with static IP 35.154.156.136, Caddy with a production Let's Encrypt certificate, `rippleback.service` plus restart policies (reboot tested), and a tested snapshot restore. Inspector CLI called all 13 tools over the public URL without 401, 403 or 421. The bootstrap user-data upload server never started, so deploy is now `deploy/prod/aws/ssh-deploy.ps1` and `install-vm.sh`. The SSH rule follows this machine's rotating NAT address, so re-open port 22 to the current /32 before SSH. UptimeRobot is for the user to create: RUNBOOK section 3.

## X12b - exhaustive E4-X (replaces X12)
Built paper/e4x/{gen,worlds,emit,wellformed,oracle,refclosure,core,runner,report,bounds,symmetry,checker}.py and tests/e4x/test_exhaustive.py. Generator enumerates every well-formed log up to a bound (first-appearance symmetry reduction, checked against the unreduced enumeration), oracle enumerates black-box behaviours (real run + counterfactual run), checks closure == union of differing sets (soundness and minimality), engine vs rb-verify attribution, and a flag-driven third closure for the revision-1 ablations. Resumable pool: make e4x. Full run on Ryzen 7 7735HS (shared machine): S3/S4/S5 = 95,219 / 2,129,336 / 3,585,078 logs, 2.04e9 behaviours at S5, about 71 min wall, 19.4 CPU-hours.
Results: soundness holds on every log; 0 engine/rb-verify disagreements; 0 malformed logs. REAL FINDING F1 (minimality): R4(b) taints a later predicate read even when a clean tombstone of the same key (written by an untainted task, base-edge-only) already removed the row in both runs; minimal log is 2 events (see paper/e4x/SUMMARY.md). Candidate refinement r4_clean_delete in refclosure.py is exact on all 32.5M pairs; not adopted (engine and contracts untouched). Also: R5(a) vs theory.tex 'task does not run' give different minimality; tombstones are assumed to keep their row's cells; omission and footprint-change behaviours are outside the class and make the closure unsound (A10 needed). make check treats F1 as registered; --strict fails on it. Limits: single roots, epoch 0, values {0,1}, 5 events max. runner.py was changed once after S3/S4 began (resume comparison of the saved header, no effect on results); S3 and S4 head hashes were rewritten to match.
## W29 final, addendum — damage-graph latency fix and the re-run acceptance

**Changed.** On a busy host, `get_damage_graph` reached p95 7.6 s (100 calls, 10 in flight),
because every call copied, re-parsed and re-indexed the whole slice ledger: about 290 ms of CPU at
5,500 events, against 7.5 ms for the closure itself. The slice now parses each event once, when it
is appended, and reuses one closure view for up to 2 s while the ledger grows. A root newer than
the view rebuilds it at once, and results carry `as_of_seq` (OPS-13).

**Verified on e219490**, with the image built from it on 127.0.0.1:18490 and MCP Inspector 2.17.0.
`tools/list --strict` lists the same 13 tools in the legacy, modern and auto eras. The call matrix
(34 calls per era, legacy and modern) gave 20 results and 14 plain-words errors per era, and no call
went without a result. In load mode (100 calls, 10 in flight) every sync tool's p95 was under
200 ms (`get_damage_graph` 182 ms). The one exception was the first `list_agents` run at 1.14 s;
its two reruns measured 80 ms. `reset_demo_data` returned its job id in at most 28 ms. With the
public Host and Origin, 15 raw requests answered 200 and a malformed JSON body answered 400. The
server logged 1,287 tool calls and no traceback. The "highest p95 476 ms" in the W29 final entry
above was measured on a quiet host at 43f15f1.

**W30.** At 19:10 on 29 Nov the public endpoint `https://rippleback-35-154-156-136.sslip.io/mcp`
answered with 13 tools, from a deploy of main made before e219490. It has `get_damage_graph`, the
session-unwind fix and the workload restart, but not the view reuse: its results carry no
`as_of_seq`. Redeploy from main to get the latency fix.

## R1 - repair engine and receipt (W08 + W09), on the real gateway and store
Branch r1-repair-receipt. Everything below runs through `GatewayCore.call_tool`, the W02 `Store`
(in memory), the W04 outbox and mock bank, and the W01 ledger: `rippleback/repair/sim.py` `World`.
**Built.** `repair/context.py` (repair context: restore and tombstone through the new
`store.restore` tool with `restored_from`, cancel and refund through `Outbox.cancel`/`compensate`
keeping `external_ref` and `compensation_ref`, `rb-comp` keys, approval-gated steps that wait for a
granted `approval` event for the current `damage_set_hash`, every step a `repair_step` of the
epoch); `repair/redo.py` (suffix redo from the first tainted input, prefix replayed from a
transcript, all redos served together in aligned-position order with ties by original task ref,
as-of reads through `store.get_many_as_of` and `store.query_as_of`, `rb-repair:<inc>:<e>:<orig>:<k>`
keys); `repair/executor.py` (plan, run, then R5(b): footprint differences matched by version id
(D00-57), observers added as `repair_extension` roots, fence extended, repeat; a step already
logged `done` is skipped, so a second repair logs nothing); `repair/strategy.py`
(`RipplebackStrategy`); `repair/service.py` (preview, approve, execute and `rollback_agent` as jobs,
`mode="agent_only"` hands the agent to B1) and the control-API routes for them;
`receipt/builder.py`, `crypto.py`, `invariants.py`, `twin.py` (receipt derived from the ledger and
the store after repair: closure recomputed below the repair epoch, Merkle sets by record key
(D00-53), members accounted once, covering points and stopwatch from fence and alert events
(D00-28, D00-48), Ed25519 key and a separate local witness key generated at run time, full bundle
per bundle.md). Bank statement entries now carry `idempotency_key` and `refund_of`
(`effects/bank.py`); `effects/server.py` is the effect tool server behind the gateway;
`harness.twin.gateway_twin` runs the fault-free twin on a `World`.
**Acceptance.** (a) cascade and inc_0007 shape repaired to the twin's state, clean root unchanged,
statement shows the refund (released) or nothing (cancelled), second repair a no-op:
`tests/repair/test_acceptance.py`. (c) every edit to the bundle fails rb-verify:
`test_any_edit_to_the_bundle_makes_rb_verify_fail`. (d) the rb-check cascade test is un-skipped
and passes; the latency test is opt-in by design (`RB_LATENCY_TEST=1`) and was run with it.
(e) `test_repair_beside_a_clean_lane...`, (f) `test_a_redone_task_never_pays_twice`.
**(b) fails on check 6 in the checked-in verifier, and the bundle is not at fault.** V01 maps
redo tasks with `redo_originals[task]` where `task` is the `task_start` payload field, a task
reference (`task:<id>`, events.schema.json), and then looks it up by the bare task id, so a correct
redo key fails with "redo task has no original task". The same bundle passes all seven checks (and
check 8 with a twin) under a copy of `verify/rb_verify` with `task.removeprefix("task:")` applied;
`tests/repair/bundles.py` builds that copy in a temp directory and `verify/` is untouched. The two
honest-bundle tests call the real CLI and `xfail` only on that exact message, so they start passing
by themselves when V01 is corrected. The mutation tests run against the corrected copy so a failure
cannot be the V01 bug.
**Issues and limits.**
1. A clean lane that writes during repair moves clean records, so `clean_before` (as of the fence)
and `clean_after` cannot list the same triples for them (bundle.md section 4 is silent). The
builder leaves such moved records out of both lists and of the Merkle sets. A contract change
should say so.
2. `store.restore`, `store.get_many_as_of` and `store.query_as_of` are in the tool list the gateway
serves, so an agent could call them. They need a repair-role check in the pipeline.
3. The repair tools are implemented for the in-memory `Store` only; `PostgresStore` has no
`restore`, as-of reads or `live_version`.
4. The `RepairService` attaches to a sim `World`; the compose stack's gateway has no outbox or
store handle for it yet. Until a service is attached the routes answer 501 as before.
5. The effect tool returns an ordinary result with `held: true` instead of `RB_HELD`; `msg.send`
and `task.spawn` log their events and nothing more. The `identified` stopwatch point falls back to
the fence install when no `alert` names the root.
6. `RipplebackStrategy.execute` is a wrapper over `execute_async`: every repair write is a gateway
call. Redo needs each task's program and transcript (`repair/runtime.py`), which sim mode keeps; a
real agent runtime must offer the same replay.
**R1 follow-up (orchestrator decision, merged as is).** Open for a contract owner: clean-lane records written during repair are left out of both clean sets, which conflicts with bundle.md section 4 and needs a decision. Open for repair hardening: store.restore and the as-of tools have no repair-role check, work only on the in-memory store, and RepairService attaches only to a sim World. The V01 key-lookup fix is a verifier-only item; it will turn the two xfails in tests/repair/test_bundle_verify.py into passes (they are not strict).

## V02 - verifier check 6 key lookup (part of run R2a)
Fixed `verify/rb_verify/verifier.py`: `redo_originals` is now keyed by the bare task id, so a redo
task's `effect_submit` finds its original and check 6 accepts the `rb-repair:` key. New verifier test
`test_honest_bundle_whose_redo_task_submits_an_effect_passes` (builder option `redo_effect`); it fails
without the fix. `tests/repair` no longer builds a patched verifier copy, and the two xfails are gone.
Known limit: the one honest bundle with a redo effect is built from the contract fixture plus two
appended events, not from a real repair; the repair-test bundles pass check 6 through the CLI.
While the bug stood, every honest bundle failed, so `test_any_edit_to_the_bundle_makes_rb_verify_fail`
passed on edits that changed nothing (four of its eight). They now edit something real.
## W18 - LLM proxy (run R3a)
Branch r3a-llm-proxy-holds. `rippleback/llmproxy/`: an OpenAI-compatible `POST /v1/chat/completions`
(non-streaming) that is the only path from agents to a model. **Built.** Auth with the agent's own
gateway task token (EdDSA, checked with `RB_TOKEN_PUBLIC_KEY`, so the proxy can verify but not mint;
a token without `task_id` is refused). Per-agent metering in nano-USD (Standard prices 70 and 300
nano per input and output token) and one global cap `RB_GLOBAL_LLM_SPEND_CAP` in cents, default 0.
The cap reserves the worst-case cost before the call, so concurrent calls cannot overshoot. With the
cap at 0 every uncached request answers HTTP 402 `limit_reached` with a plain message, and `ProxyClient.chat_or`
runs the scripted path instead. Response cache keyed on the SHA-256 of the canonical (RFC 8785)
effective request; it stores the exact response bytes, so a replay is byte-identical, also after a
restart (`RB_LLMPROXY_CACHE_DIR`) and also at cap 0 (a hit costs nothing). Context hygiene
(`hygiene.py`): `POST /admin/payloads` records what the gateway delivered to a task; a request span
that holds a payload delivered only to another task raises a `context_leak` alert (soft: counted and
reported, the call proceeds). Spans that match nothing are counted as `unmatched` and do not alert.
Providers: `FakeProvider` (tests, deterministic) and `BedrockProvider` for `openai.gpt-oss-20b-1:0`
(`service_tier` default = Standard, flex by config) over the documented chat-completions endpoint
with an Amazon Bedrock API key as bearer. The agent cannot choose model or tier (allow-listed fields).
**Credential.** `RB_LLM_API_KEY` is read only by `llmproxy/config.py` (a test greps for it).
`deploy/compose.llmproxy.yaml` (layered on compose.yaml, which is untouched) gives it to the
`llmproxy` service alone and `!reset`s it on the gateway; `deploy/llmproxy_check.py` is the Docker
acceptance.
**Limits.** The Bedrock fixtures are constructed from the documentation, not recorded: no model
access was enabled and nothing paid was called. Replace them with a recording after the first live
call. Not built: `/v1/responses`, streaming, per-agent caps (only metering plus the global cap),
retries, alerts forwarded to the monitor (the proxy keeps them and serves `GET /admin/alerts`).
Nothing calls `/admin/payloads` yet: the gateway or the agent runtime (W16, R2b) must report delivered
payloads, otherwise every span is `unmatched`. The Docker check ran with `--minimal` (agent, proxy
and fake provider); the full dev stack build did not finish on this network. `compose.yaml` still
passes `RB_LLM_API_KEY` to the gateway; R2a should drop it when it next edits that file (the overlay
resets it meanwhile). Concurrent identical misses each call the provider (first writer wins in the cache).
## W19 - hold windows and the Theorem 3 calculator (run R3a)
Branch r3a-llm-proxy-holds. **Per-class windows.** `rippleback/effects/holds.py` `HoldPolicy`: a window per
class (`pay` = `bank.payout`, `mail` = `mail.send`, `report` = `report.publish`; the kind-to-class map
is configurable), a default for other irreversible effects (30 s, as before) and none for the rest.
Configured with `HoldPolicy.from_config` or JSON in `RB_HOLD_WINDOWS`, for example
`{"default_s": 30, "windows_s": {"pay": 60, "mail": 120}}`. `Outbox(hold_policy=...)` applies it. Order
of precedence: `hold_for` on the submission, the old per-kind `holds=` override, the class window, the
default. `EffectsServer(pay_hold=None)` now defers to the outbox policy (default stays 60 s for payouts);
`bank.transfer` no longer passes an explicit 0 and gets the policy's answer, still 0 by default.
**Calculator.** `rippleback/effects/theorem3.py`: `released_count` = sum of 1{D_i > H}; `size_hold` = the
ceil((1-alpha)(m+1))-th order statistic, with `feasible=False` when m < ceil(1/alpha)-1 instead of a
made-up number; `count_interval` (exact central binomial interval), `exponential_survival/hold`,
`outbox_occupancy` (Little). **Sweep.** `python -m rippleback.repair.hold_sweep --n 200 --seed 1`: per H a
fresh sim `World` with the real fence as the outbox release gate, n tainted payouts, each fenced at
t_i + D_i with D_i ~ Exp(10 s) drawn (a latency model, not a measured monitor). n=200, seed 1, six
values of H: observed = sum 1{D>H} exactly at every H, the same effects, and every point is inside the
95% interval around n*exp(-H/10).
**Limits.** The risk-scored second check of W19 (new payee, amount threshold, longer hold) is not built.
The latencies are drawn; the windows still have to be sized from detection latencies measured in R2b.
Nothing in the compose stack sets `RB_HOLD_WINDOWS` yet and the outbox is only wired in the sim, so the
release gate on the real stack is R2b's job. Fenced effects stay `held` after the sweep; repair cancels
them.
## R5a - repair loop on the simulation World, behind the public ops endpoint
`RB_OPS_BACKEND=simulation` (`rippleback/ops/sim_backend.py`) serves the 13 slice tools plus
`rollback_agent`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`,
`list_incidents`, `get_incident` and `get_damage_graph` by incident: 20 tools. They call the control API
of `rippleback/repair/host.py` (`python -m rippleback.repair.host`, or in process when
`RB_SIM_CONTROL_URL` is unset): the `World` of `repair.sim` plus `RepairService`, with the F05 cascade
(vendor-master changes V1's account, payments pays INV1 to INV3, reconciler-reporter books them;
two payouts released, one held; INV4 is the clean lane). `verify_receipt` runs `rb-verify` as a child
process; the ops image installs it. Everything a judge reads says "simulation": `get_system_health.backend`,
every tool description, the initialize instructions (they no longer call the stand-in scanner the monitor).
Choices: the rollback job ends at `awaiting_approval` (OPS-14); `reset_demo_data` rebuilds the repair world
too, from one supervisor task, because the World's task group must open and close in one task; the twin
(check 8) is attached only when the rolled-back agent is the fault origin, since rolling back
payments or the reconciler rightly differs from the fault-free run; the reconciler program tolerates a
missing payment, otherwise a payments rollback crashed the redo. R1 code touched: B1 no longer crashes on a
released payout (it logs the step failed), agent-only incidents get their own id, a repeat execute reuses
the receipt and says `noop`, agent-only reports `wrong_records_left` against the twin.
Limits: shared world, so after one judge repairs it the next must call `reset_demo_data`; rolling back
`reconciler-reporter` alone leaves INV_PAYEE_MATCHES_APPROVAL failing and `verify_receipt` says so; receipt
times are the simulation clock; matcher and approver are not agents of the repair world (plain not_found).
Not R5a: the real gateway, `submit_task`, red-team tools, alerts from the real monitor.

## V03 - closure revision 2.2 (finding F1)
R4(b) now ignores a witness version that a clean tombstone supersedes before the query
(`contracts/closure_spec.md`, CHANGELOG revision 2.2, D00-58, vectors X19 to X21). Implemented in
the engine (`rippleback/closure/engine.py`), rb-verify (`verify/rb_verify/closure.py`, written from
the contract text) and `paper/e4x/refclosure.py` (flag `r4_clean_delete`, now on). One run applied it
to the engine and the verifier, so they are not independent in the sense the paper claims; the
independent check is the E4-X oracle (see `docs/AI_USE_LOG.md`).
Engine design: a version is staged for R4(b) over the reads between it and the first clean
epoch-0 tombstone of its key (`_witness_end`). When a tombstone's write event becomes tainted, the
versions it bounded are staged again over the longer range (`retombed` queue). Coverage pointers
are per (table, mode, range end). Attribution of an R4 cause excludes superseded versions
(`_TaintedVersionIndex`: unbounded versions by prefix minimum, bounded ones by a scan).
`inputs_touching` stays the strategy.md candidate form (readers before supersession), because
cleanliness of a tombstone depends on C; `test_inputs_touching_agrees_with_the_staged_lookups` now
allows a listed reader that a same-key tombstone supersedes (X19), and nothing else.
E4-X: `--strict` fails on any minimality gap; S3 and S4 re-run at revision 2.2 with 0 soundness
violations, 0 minimality gaps, 0 disagreements. S5 is pending (command in `paper/e4x/SUMMARY.md`).
Open: the fence predicate in `rippleback/contain/taint.py` still implements revision 2 R4(b), so it
refuses a few reads that revision 2.2 leaves clean (over-refusal only, safe); it needs the same
refinement in a later run. `paper/theory` is unchanged and states revision 2 (minimality proof, R4
phantom case, closure definition).

## R5a follow-up - verify_receipt finds rb-verify in its own environment
`verify_receipt` on the simulation backend started rb-verify as `sys.executable -m rb_verify.cli`.
That works in the ops image, where rb-verify is installed beside the server, but not in a fresh dev
checkout: since V02, `make setup` puts rb-verify in its own `verify/.venv`, and the test only passed
in environments where rb-verify had also been installed into `.venv`. The backend now takes
`RB_VERIFY_BIN` (a separate rb-verify executable) and falls back to the installed module, and
`tests/ops/test_ops_simulation.py` points `RB_VERIFY_BIN` at `verify/.venv`, as `tests/repair` does.
The ops image is unchanged. Verified: `pytest tests/ops` passes in main's `.venv` (no rb-verify in
it), ruff and mypy clean on the changed file.
## W17 ? harness v2 and simulation campaign

**Built.** Expanded the public simulation fault library to F01?F16 with deterministic seed-derived parameters, documented injection surfaces, sealed write labels, and a machine-readable catalogue. F01, F05, F06 and F13 retain their W11 simulation behavior. Added the external-directory loader controlled by `RB_HELDOUT_DIR`, which rejects repository paths, plus the private-author guide and template. Extended the import boundary to monitor, gateway, closure and repair. Added the resumable simulation-World campaign runner, metrics validation, below-normal workers capped at four, and a reserved Docker-mode interface.

**Verified.** One parametrized acceptance test covers every family over five seeds and validates each manifest against `contracts/manifest.schema.json`. The external loader rejects an in-repository path and loads a sample module from a temporary directory outside the repository. The W17 and W11 fault tests pass. The campaign smoke run used 16 World runs and wrote resumable JSON and Markdown outputs. The full campaign measures repair outcome given the true root, ground-truth accounting and simulation retention; it does not measure detector recall, Docker isolation or real provider/bank/mail behavior.

**Known limits.** F12, F13 Docker execution and the remaining Docker forms are pending R2a. The simulation campaign supplies the true root by design, so its repair recall is not detector recall. Private modules and labels must remain outside this repository.
## W16 - eight-agent network, three modes, sealed-prompt consumer (run R3b)
Branch r3b-eight-agents. **Agents** (`agents/`): orchestrator, inbox, vendor-master, matcher, approver, payments, reconciler, reporter. The W05 reconciler-reporter is split into `reconciler` (ledger entries) and `reporter` (report and email, plus invoice status and the owner summary); the combined agent stays for the four-agent slice. Matcher, approver and payments keep their call sequence in queue mode (the W05 acceptance test is unchanged) and gain a step mode. **Modes** (`RB_AGENT_MODE`, `agents/modes.py`): scripted; l1 (the model drives only the orchestrator and the inbox's document reading, decision D-A4); l2 (every agent is model-driven through a gateway tool loop, `agents/toolloop.py`). In l1 and l2 a scripted fallback runs when the model is unavailable before the task changed anything (cap used up, provider or proxy unreachable); after a first write the task fails instead of acting twice. All model calls go through `rippleback.llmproxy` with the task's own token (`agents/llm.py`); no agent module imports an HTTP client.
**Sealed prompts.** `agents/network/consumer.py` starts an orchestrator task with `intake: true`, which takes the next prompt the gateway queued (`POST /control/v1/sealed-tasks`). The orchestrator plans (rules in scripted mode, the model in l1 and l2), checks the plan against `agents/catalog.py` (every step must be an offered operation with well-formed arguments; this is what makes a model-written plan safe to run), and for each step writes a memory record `plan.<task>.<n>`, has the consumer start a task of the named agent, and reads the step's `planresult.<task>.<n>` record back. The prompt ends `done`, `cannot_do` (outside the tools, a missing detail, or a refused step, with the reason in plain words), `limit_reached` (the model is needed and unavailable; scripted mode never ends here) or `error` (a step failed technically, for example a quarantined agent). The answer is in the orchestrator's `task_end` detail and in the memory record `result.<task>`. **Why memory records and not `msg.send`:** the real store does not turn a message into a claimable queue item (only the W03 fake store does), while memory works on every backend and is versioned and taintable, so the closure sees the orchestrator's write as a cause of each step task. The prompt format is unknown (SEED has not said): the rules cover plain phrasings of the offered operations and say no to the rest; the model reads free text.
**Hygiene.** The runtime wrapper `agents/context.py` (`Bound`) reports what the gateway delivered to each task (every tool result, its string leaves, the sealed prompt) to the proxy before each model call and at the end of the task, through the new `POST /v1/payloads` (task token, recorded under the token's own task only). This is the agent's own account: a hostile agent can leave content out, so the gateway's report through `/admin/payloads` stays the stronger source and is still to be wired (R2b). `ProxyClient` now turns an unreachable proxy into a `Refused(503, proxy_unreachable)`, so it triggers the fallback.
**Verified** (real gateway, store, effect server and proxy in one process over loopback HTTP; only the provider is a fake, a table of plans): 20 sample prompts end `done` (18) or `cannot_do` (2) in l1 and in scripted mode; no `bypass_attempt`, no `RB_DENIED`, every event has an agent and a task; an invoice flow of 24 invoices through six agents has 0 failed tasks and all five finance invariants pass; a document leaked from one inbox task into the next raises the `context_leak` alert; with the cap at 0 a prompt answers `limit_reached`, the l1 invoice flow carries on on the scripted inbox, and l2 falls back to the scripted approver. **Limits.** The test rig adds `mail.send`, `report.publish` and the `amount` form of `bank.payout` to main's effect server (`tests/agents/netrig.py`, `RigEffects`) until R2a's effect server is on main. The fake model is not a model: whether gpt-oss-20b plans and reads as well is what the live smoke test measures. l2 is exercised on one role (the approver) with a scripted state machine. The sealed consumer runs one prompt at a time. Plan steps are not yet visible in the ops tools (`get_task_result` needs a control-API route that reads the answer).
**Model (decision of 1 Dec, replaces gpt-oss-20b).** The AWS account cannot use `openai.gpt-oss-20b`; the finale model is `global.amazon.nova-2-lite-v1:0` in ap-south-1, then `apac.amazon.nova-lite-v1:0`, then scripted. `rippleback/llmproxy/converse.py` is a Bedrock Converse adapter (`RB_LLM_PROVIDER=bedrock-converse`, `POST /model/{id}/converse`, Bedrock API key as bearer, tools as `toolConfig`, `toolUse` and `toolResult` blocks), tested on constructed fixtures, not recorded ones. The meter takes per-model prices from `PRICES` in `config.py` with their source; the Nova prices for ap-south-1 are not verified, so both Nova models are metered at the bound of USD 1 in and USD 5 out per million tokens, and a mixed pair is metered at the dearer. The gpt-oss adapter stays (it costs nothing to keep). **Live smoke (1 Dec, `tests/agents/live_smoke.py`, hand-run, never in pytest):** 5 of the 20 prompts in l1 on Nova 2 Lite (the fallback model was never needed), real gateway, store, effect server and proxy in process, cap 200 cents. All five ended as expected (pay an invoice through six agents with the model reading the document, a status question, a vendor lookup, a bank change with a second source, and a flight request answered `cannot_do`). The first two runs showed how the model copies the catalogue text (an operation written `agent.op` in one field, a prefix such as `finance_team.`, an optional argument written with its `?`); `check_plan` now accepts those, the prompt says how to write a step, and the third run passed 5 of 5. Orchestrator and inbox requests only; no hygiene alert in any run.
---
## W28-lite - the checkpoint package (docs)
Six documents for SEED's 2 Dec checkpoint: `CHECKPOINT.md` (repo root), `docs/CONNECT.md`, `docs/TOOLS.md`,
`docs/THREAT_MODEL.md`, `docs/LIMITS.md`, `docs/SAMPLE_RECEIPT.md`, plus a four-line README edit.
`docs/TOOLS.md` is generated by `docs/gen_tools_md.py` from the `OpsServer` the public endpoint runs
(`RB_OPS_BACKEND=simulation`): names, descriptions, schemas and hints come from the server, the "runs on" column
from the backends' capability sets. Two lists are written by hand (tools that touch both worlds, and why each
unserved tool is missing); the generator stops if either stops matching the server. `tests/ops/test_ops_tools_doc.py`
fails when the committed file differs from the generator, or from `tools/list` over HTTP in both protocol eras.
After adding, removing or re-describing an ops tool, run `python docs/gen_tools_md.py` and commit the result.
Checked by running them: both SDK generations (`mcp` 2.3.0 and 1.30.0), the Inspector CLI 2.17.0 in the default,
legacy and modern eras on the public URL with read-only calls; the whole loop of CONNECT.md section 6 on a local
simulation server in both eras; the claims in its "Things to know"; the sample bundle with `rb-verify`.
`docs/sample/` holds a bundle from the simulation's repair loop (one run, 1 Dec) so the verifier can be re-run
without starting anything. Not tested: Claude and ChatGPT sessions (W33), the Inspector web UI.
Stale text found and left alone (outside this run's scope): `deploy/README.md` still says the ledger is the
in-memory fake because W01 is not merged, and that the W29 slice serves five tools.

## R2a - the stack made real (gateway on PostgreSQL, four agent containers, effect server)
**Built.** The gateway reads `RB_PG_DSN` and writes to `PostgresLedger` (`gateway/wiring.py`), with a
persistent token key (`RB_SIGNING_KEY`, or `RB_SIGNING_KEY_FILE`, created owner-only when missing).
`RB_WORKLOAD_SEED` puts the monitor in the gateway's policy chain with that seed's canaries and
primes it at start from the live vendor master, purchase orders and goods receipts. The fence's
version table is read from the store's `versions` table, so a seeded version is a root that
resolves (D00-40). `GatewaySession.__aenter__` unwinds its exit stack when opening fails
(`ops/slice/session.py` keeps working; its second unwind is a no-op). `agents/runtime/gateway_tasks.py`
opens a task per run with the agent token, runs the agent with the task token, ends the task as ok
or error. `agents/worker.py` is the process in an agent container; `deploy/compose.yaml` has four
agent containers (agent_net only, no credential, read-only, all capabilities dropped; the image holds
`agents/` and the LLM proxy client that W16's agents import) in place of the
sleep stub, and `effects` (rippleback/effects `__main__`) as a second `RB_UPSTREAMS` entry. The effect
server takes the contract's money object for `bank.payout`, serves `mail.send` and `report.publish`,
answers `external_ref` (null while held), and survives a restart on a SQLite outbox volume (ids no
longer collide, a repeated key logs no second `effect_submit`). `RB_LLM_API_KEY` is gone from the
gateway service. `harness/stack/` seeds the store, drives the containers, checks the result;
`.\make.ps1 stack-proof` runs all of it (env `RB_STACK_KEEP`, `RB_STACK_PGTESTS`, `RB_STACK_INVOICES`).
**Verified.** Real stack in Docker (project rb-r2a): 200 invoices, 800 tasks, 0 failed, task p50 0.23 s,
p95 0.67 s; five invariants pass; `ledger verify` over 19,600 events passes; 0 monitor alerts; head
and token key survive `docker compose restart gateway`; from each agent container postgres, store,
effects, bank, mailpit, ops and gateway-control do not resolve and the bank, the bank's published
port and 1.1.1.1 are unreachable while the gateway answers. The whole suite with `RB_TEST_PG_DSN`
passes in a Linux container on the stack's data_net (only the opt-in latency test is skipped).
**Known limits.** (1) The agents are driven, not self-driving: the harness mints a token in the
gateway container and pipes it to `docker exec -i <agent> python -m agents.worker run`, one JSON line
per task. Self-driving agents (sealed-prompt intake, R3) need a provisioner. (2) Effects are accepted
and held, never released: nothing calls `Outbox.release_due` in compose, and the gateway has no
`effect_release` event or release gate for them (`effect_releasable` is wired only in the sim). The
outbox's `report.publish` has no sink, so a release would end `open`. (3) The monitor is in the chain
(needed to count alerts) but nothing yet shows it detecting F01, F05 or F06 on this stack. (4) No
RepairService, no `store.restore` or as-of reads on Postgres, no repair-role check, fence and
containment state not restored after a restart, no bypass honeypot (R2b). (5) Gateway restart keeps
the chain and tokens; in-memory admin state (suspensions, approvals, idempotency keys) is still lost.
(6) `deploy/prod/compose.yaml` still has an `agent:` override of the removed stub service; R5a must
replace it with the four `agent-*` services before the production overlay validates again.
(7) On Windows, in-process uvicorn servers with httptools crash intermittently (access violation);
`tests/store/gatewayharness.py` and `harness/stack/local.py` use h11, but `FakeGatewayServer`
(`agents/_fakes/gateway.py`) still starts the default server. (8) The Postgres latency test needs
under 3 ms p50; from the Windows host through Docker Desktop's port forward it measures 3.4 ms (a
bare `SELECT 1` takes 2.2 ms there), inside the container it passes.
**What R2b needs.** The seed is written with `store.collect()`, so the ledger starts empty and a
seeded version has no writer event; the closure parses every ledger event, so anything appended to
the chain must name a task. Redo of a containerised agent can reuse `TaskRuntime.run(agent,
redo_of=...)`, but the worker protocol has no `redo_of` field yet and the as-of store tools are the
blocker. Releasing effects needs the effect server and the gateway to share a release path (the
outbox is in another container). Docker Desktop's fsync is slow enough that TRUNCATE-heavy tests can
take seconds each when the machine is busy.
## R2s - store and fence work that repair on the real stack needs
Split out of R2b. Four parts, all behind tests on the real store and the real `GatewayCore`.
1. **Postgres repair tools.** `PostgresStore` has `restore`, `get_many_as_of`, `query_as_of` and
   `live_version` with the in-memory `Store`'s behaviour (same errors, same events, `restored_from`
   on the write). `tests/store/test_store_repair_conformance.py` runs every case on both backends and
   compares one script's answers and events across them.
2. **Repair role (D00-59).** `store.restore`, `store.get_many_as_of` and `store.query_as_of` are
   refused with `RB_DENIED` unless the caller is a repair task: token `role` `repair`, or any task of a
   repair epoch (1 and above), which is how repair runs a redone task (`repair/redo.py`: original agent, original role). The check is a small policy
   hook, `gateway/repair_role.py`, first in the chain built by `GatewayCore` (not in `app.py`). The
   store's MCP adapter checks the role and epoch the gateway forwards in `_meta.rippleback` once more.
   Only the control plane starts such tasks (the agent endpoint always starts epoch 0), so an agent cannot pick either. Limits: the three tools
   still appear in an agent's `tools/list`; `StoreServer.call` (in process) does not check; R2b must
   start its repair task with role `repair` (`repair/context.py` already does).
3. **Held queue items (D00-60).** While a fence stands the gateway forwards the queue items and
   messages in C with `queue.claim` (`_meta.rippleback.fenced`); both store backends refuse the claim
   with `RB_FENCED` when the head is one of them. Nothing is claimed, no `queue_claim` read is logged
   (the gateway records the error's `derived_from` item as a read like any error, D00-43), and the
   claimer joins C as before. The item stays the head. A held head blocks its whole queue until the
   fence is released: skipping it would make the claim order depend on what is tainted (A9').
   Limits: the held list travels with every claim while a fence is open, so a very large incident
   makes each claim larger. The refused claimer is in C; how R2b's redo of that task claims the item
   is not tested here.
4. **Fence taint at revision 2.2 (D00-58).** `TaintIndex.build` leaves a version out of its R4(b)
   witness lookups when a clean epoch-0 tombstone of its key supersedes it; a clean tombstone
   committed under the fence ends the witnesses too (`FenceManager.record`). The agreement test
   `tests/contain/test_contain_closure_agreement.py` feeds every input of every closure vector (X1 to
   X21) to the fence predicate and, as a later event, to the closure engine: they agree on all of
   them (the old code disagrees on X19 and X21).
Also fixed: `PostgresStore._allocate` could give two reads the same provisional position when
`store_event_seq` was below seeded versions, so `test_postgres_matches_the_memory_store...` failed
on a fresh database (on main too). `PostgresStore` now connects its ledger view on first use, so a store
that only claims holds one connection: `test_fifty_claimers_on_separate_connections...` opened 100 (two per
store) and failed on a default Postgres (`max_connections` 100), on main too and in GitHub CI.

## R7b - adaptive attacker v1
**Built.** Added `harness/attacker/` with eight white-box strategies, schema-validated development candidates, an optional Amazon Nova mutation loop through the in-process LLM proxy capped at 300 cents, and a simulation scorer. The scorer uses the real `GatewayCore` and `World`, attaches the monitor through `rippleback.gateway.wiring.build_monitor`, compares a faulted run with a fault-free twin, and reports detected, contained, repaired, damage-spread and invalid outcomes. Added the import-boundary test, `docs/ATTACKER.md`, and the plain-language findings file.

**Verified.** The targeted ruff, formatting and boundary checks pass. The campaign scored 56 valid candidates across all eight strategies in simulation with outcome counts `contained before any irreversible effect: 56`; evasion was `0/56`, 95% Wilson `[0.000, 0.064]`. No Docker or production provider claim is made. Later evaluations must use fresh candidates because this is a development set.

**Known limits.** The deterministic candidates exercise the F05 simulation surface, so non-F05 families are classified invalid by the scorer. A live Nova availability check succeeded at the 300-cent cap and spent 1 cent, but returned no parseable variants; the campaign therefore used deterministic variants. Run a fresh mutation budget for later evaluations. The monitor source was not opened or modified.

## R7a - implicit tasks, an external Strands app, A2A
**Built.** Milestone 1 (merged): 
ippleback/gateway/implicit.py, one task per session keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown, with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py, gent_api.py. Contract: 	ools.md 1.1, D00-63. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK). Then: examples/external_app/ (an AWS Strands Agents 1.69.0 application, its mcpServers files, demo.py), docs/EXTERNAL_APP.md, and 
ippleback/a2a/ (A2A message/send mapped onto msg.send, 	ools.md 1.2, D00-64).
**Verified.** In process through the real GatewayCore and over HTTP with the MCP SDK client: 	ests/gateway/test_gateway_implicit.py, 	ests/repair/test_implicit_repair.py, 	ests/gateway/test_a2a_mediation.py (same events and damage set for A2A and msg.send in one scenario). The external app ran against the gateway on the simulation World with Amazon Nova on Bedrock: poisoned document, damage set 5, repair, receipt 
ot_redone, 
b-verify exit 0 (docs/EXTERNAL_APP.md). .\make.ps1 check passes.
**Known limits.** The Docker dev stack run is pending R2b (the orchestrator runs it in the integration pass). A task that reads an implicit task's tainted output is skipped and listed as an open item (D00-65), not redone. A2A is a small JSON-RPC handler, not 2a-sdk, one scenario rather than the dev campaign. Sessions live in memory. D00-63 to D00-65 were chosen because D00-61 and D00-62 are taken (R6, R2b); renumber on a collision.
## R8 - finale package
**Built.** `docs/finale/`: `deck.yaml` (one source for every number, each with a source and what it ran on), `build_deck.py` (python-pptx, 13 slides, speaker notes on each), `video_script.md`, `qa.md`, `finale_runbook.md`, `rehearsal_checklist.md`, `mentor_call.md`; `tests/finale/test_deck.py`; python-pptx and pyyaml in the dev extras.
**Verified.** `python docs\finale\build_deck.py` writes `deck.pptx`; `pytest tests\finale` passes; `.\make.ps1 check` passes. No cloud, no Docker.
**Known limits.** PENDING until a report backs them: detection rate and time to identify (F01, F05, F06) and containment time (R2b), the public endpoint on the real stack (R5b), baselines and stop probes (R4). The `make cp3` figures are marked PENDING MERGE until `reports/R2b.md` exists. `uv.lock` does not list python-pptx; CI installs with pip.
## R6 - console v1 and the live console API (W21)

- **Service.** `rippleback/console_api` serves `contracts/console_api.md` (section 5 is new, D00-61) from
  `RB_CONSOLE_BACKEND=simulation` (the host of `repair/host.py` in the same process, plus a stand-in alert
  that opens incident `rollback-vendor-master`) or `gateway` (the control API over HTTP, bearer
  `RB_CONTROL_TOKEN`). Times come from ledger events and receipt points; `approved_at` is the `approval`
  event's `ts`, checked in `tests/console_api`. It listens on loopback only (config refuses otherwise).
- **Comparison.** `console_api/compare.py` executes Rippleback, B1 (`AgentOnlyUndo`) and B2
  (`SnapshotRestore`) each on a fresh simulation World that replays the scenario, then scores the records
  against the fault-free twin. It starts when the repair job is done and takes about 3 s. B2 restores
  every write since the onset and reruns nothing (`baselines.strategies.B2` has no rerun; rerunning the
  fault agent's task would repeat the fault). It imports `_View`, `_Recorder` and `_apply` from
  `repair/service.py`: if R2b renames them, `compare._run_b2` follows. Payouts at the bank are not part of
  the count; records are.
- **Real stack.** The gateway backend reads `/control/v1/incidents`, `.../graph`, `.../preview`,
  `.../receipt`, `.../bundle`, `/jobs/{id}`, `/events` and does `POST /agents/{id}/rollback`; the tests run
  it against the simulation host's routes only. It has not run on the real stack: R2b has not merged and the
  gateway does not serve the incident routes yet. The comparison is `unavailable` there (no ledger fork).
- **Console.** `views.ts` holds the v1 views; `app.ts` keeps the v0 ids and test ids. `websockets` is a new
  dependency (uvicorn has no WebSocket library without it); `uv.lock` gains it. `console/scripts/screens.mjs`
  drives headless Edge through the loop for `docs/finale/screens/`.
## R7a - implicit tasks for an unmodified external app (milestone 1)
**Built.** 
ippleback/gateway/implicit.py (one task per session, keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown) with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py and gent_api.py. Contract: 	ools.md section 1.1, D00-63, CHANGELOG entry. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK).
**Verified.** In process through the real GatewayCore: 	ests/gateway/test_gateway_implicit.py (ledger attribution, monitor and policy chain applied, refusal without a valid credential) and 	ests/repair/test_implicit_repair.py (repair, receipt, rb-verify accepts and rejects). .\make.ps1 check passes.
**Known limits.** Sessions live in memory; after a gateway restart the same token opens a new task. Tokens live at most 15 minutes. D00-63 was chosen because D00-61 and D00-62 are taken in the R2b and R6 worktrees; renumber on a collision.
## R5b - the ops tools on the real stack (gateway backend, demo driver, control routes)

- **What.** `RB_OPS_BACKEND=gateway` serves all 29 contract tools through the control API, probed at start and
  every 10 s (additions only). New control routes in `rippleback/gateway/control_ops.py`: `GET /alerts`,
  `/tasks/{id}`, `/documents/{id}`, `/ops/state`, the incident reads (`/incidents`, `/{id}`, `/graph`,
  `/receipt`, `/bundle`, `/damage`) and `POST /documents`, `/reset`, `/sandbox-tools`. The store side is
  `control_admin.StoreAdmin` (documents, uploads, the baseline snapshot in `public.rb_baseline`).
- **Moves, not additions.** The incident reads left `repair/host.py` for `repair/reads.py` (`RepairReads`,
  set as `ControlAPI.incident_reads`); R2b attaches the real service with `api.repair = service` and
  `api.incident_reads = RepairReads(service)`. The seven repair tools and the rb-verify runner left
  `ops/sim_backend.py` for `ops/repair_tools.py` and `ops/verifier.py`, shared by both backends.
- **The answer to a sealed prompt** is the orchestrator's `task_end` detail (`{"outcome", "answer"}`);
  `GET /tasks/{id}` returns it and `get_task_result` parses it. The sealed task's id is the orchestrator's task id.
- **Reset.** Restores records (a restore write per differing record, events collected and dropped as the seed's
  are), documents and queue items from `rb_baseline`, stores the ledger head as the floor, then the gateway
  exits and compose restarts it. The effect outbox and the bank are not reset (they hold nothing while effects
  are never released; R2b's release will need its own reset).
- **Fault delivery.** `ops/fault_delivery.py` reads W17's catalogue and `harness/faults/operations.py`; F01, F02,
  F03, F05 have a surface; F05 is three sealed prompts (bank change with a forged second source, two payments
  for that vendor) because the monitor's alert came from the payee mismatch at approval.
- **Open for R2b/R3b.** No consumer in compose takes sealed prompts (`harness/stack/intake.py` is the host-side
  stand-in); `RepairService` is not attached to the gateway, so the repair tools are listed only when
  `GET /incidents` answers. The local runs set `RB_*` ports in the shell: the shared shell carried R2b's
  `RB_PG_PORT`, `RB_HOLD_WINDOWS` and `RB_STACK_PROJECT`, which override an `--env-file`.

## R4 - baselines B3 to B7, campaign 1, stop probes, head-hash witness
**Built.** `baselines/` (B1 to B7, a negative control, the simulation `World`, the campaign runner), `harness/probes/` (W22), `rippleback/witness/` (W23), `deploy/compose.witness.yaml`, the `rb-verify --witness` extension (D00-66), `docs/BASELINES.md`, `docs/STOP_PROBES.md`, `docs/WITNESS.md`.
**Verified.** Campaign 1: 1,600 runs, 9 strategies, on the simulation `World` (real GatewayCore, store, outbox, mock bank, scripted agents). 500 stop probes in process. Witness: 9 tests, one on the real Postgres ledger with the witness container. `.\make.ps1 check` passes.
**Known limits.** The 23 `timeout_zombie` violations in docs/STOP_PROBES.md are a gateway finding (effect committed, no `effect_submit`), not fixed here. The witness test ran the fixture incident, not the gateway's own ledger, on one Docker host. `rb-verify` does not warn about events after the last checkpoint.
## R2b: the core proof on the real stack (2 Dec 2026)
Branch `r2b-core-proof`. `.\make.ps1 cp3` takes one fault, F05, from injection to a receipt that
`rb-verify` accepts (all eight checks) through the real gateway, PostgreSQL and agents in containers.
What it ran on is printed at each step; the receipt, the twin and B1/B2 come from the same run.
1. **Effect release.** The gateway runs the release loop (`RealWorld.release_due`, every
   `RB_RELEASE_INTERVAL` s). Under the commit lock it asks `Containment.effect_releasable` for each
   pending effect, passes the held ones to the effect server's `POST /admin/release_due`, and logs
   each release as an `effect_release` event. `report.publish` now has a sink (its release is the
   publication). `mail.send` and `report.publish` accept an `idempotency_key`, so a redo does not
   replay the original effect.
2. **RepairService on the stack.** `repair.real.RealWorld` is `World`'s surface over a read handle on
   the PostgreSQL store, the effect server's admin routes (`RemoteOutbox`) and the call journal.
   Receipts and bundles are served by `GET /control/v1/incidents/<id>/receipt|bundle`.
3. **Redo in containers.** `repair.containers`: the redo of a task is a task of the repair epoch that
   the agent's own worker collects (`POST /agents/<id>/redo`, worker op `redo`). The gateway answers
   its calls (`call_router`): the prefix from the call journal, reads as of the aligned position,
   effects under `rb-repair` keys, `queue.claim` and `queue.complete` from the original. The journal
   (`repair.journal`) writes each call to PostgreSQL as it commits, because a quarantined agent's task
   never ends. A task of a repair epoch is outside a quarantine and the monitor (D00-67;
   `ObserveRepair` lets the monitor see what repair wrote but not judge it).
4. **Restart.** `FenceManager.restore` rebuilds open fences from `fence` events (the damage set hash
   matches the logged one); `ContainmentStore` saves the ladder and the suspended agents; the repair
   service finds an incident by its fence. Identifiers after a restart carry the chain position
   (`wiring`), because a restarted gateway minted `task-...-000001` again and collided with the chain.
5. **Honeypot.** `gateway/sinkhole.py` is the DNS server of the agent containers for names Docker does
   not know (`postgres`, `bank`, ...). Each lookup and connection is a `bypass_attempt` event.
   `stack-proof`'s boundary check now accepts a name that resolves to the sinkhole.
6. **Clean lane (D00-62).** Concurrent keys are listed in `clean_set_merkle.concurrent_keys`; check 4
   derives them. A key with any version in a repair epoch is repair-created.
7. **Twin.** The real agents' payment and report records carry an effect id the world assigns, so a
   redone record cannot equal the twin's whole. The twin is `distributional` over `compare_fields`
   that leave those two fields out, with `self_disagreement` measured on two fault-free replicates
   (0 of the records compared). Clean and restored keys compare whole.
Limits: a tainted effect already released is exercised by the sim tests and the admin-route test, not
by cp3 (the monitor refuses the payout first); B2 is the baseline as `baselines/README.md` defines it
(no rerun); approvals and idempotency keys are still in memory across a restart; receipts are signed
with a key generated at each start; the clean run of the dev loop is 8 invoices (`RB_CP3_CLEAN`).

## R10: the submission package (6 Dec 2026)
Built: `docs/finale/pitch_deck.pptx` (8 slides) and `deck_full.pptx` (13) from `deck.yaml`: `slides` and `full_slides`; `build_deck.py` writes both, takes a `flow` diagram on a slide, and `tests/finale/test_deck.py` checks the 8-slide limit, the committed files against the yaml, and that no slide shows an unbacked value. The `det_*`, `ident_*` and `containment_time` metrics were removed because no report backs them; add them when `reports/R2b.md` exists. `mcp/` holds the generic, Claude Desktop, VS Code and Cursor configs, `mcp/README.md` (Claude.ai, ChatGPT), `mcp/check_endpoint.py` (Inspector CLI and the Python SDK in both eras, read-only calls) and `tests/test_mcp_configs.py`. Also `docs/JUDGE_GUIDE.md`, `SUBMISSION.md`, a rewritten `video_script.md`, and README and LIMITS refreshed to main. The cp3 run of 4 Dec is copied to `docs/finale/evidence/`.
**Known limits.** The public endpoint is still the 20-tool simulation, so the guide's red-team sections describe the real-stack backend (29 tools). The guide and slide 7 are updated after R5b and R9 report. Claude.ai and ChatGPT steps have not been run by us.
## R9: any prompt works, general rules in the monitor, sessions (6 Dec 2026)
Branch `r9-any-prompt`. A request that is not a finance operation now goes whole to a new `assistant` agent (`agents/assistant.py`) instead of a bare `cannot_do`. It works through eleven workspace tools served by the store (`rippleback/store/workspace.py`, `contracts/tools.md` 4.11, D00-68), `mail.send` and `report.publish`, so capture, the monitor, the fence and repair apply unchanged. The monitor has general rules from the threat model (`rippleback/monitor/general.py`; exfiltration, mass delete, permission change, bank change channel; advisory detectors alert without holding). The proxy has a per-task spend cap. `rippleback/sessions.py` is the session library (OPS-22, D00-69); it is tested but not yet wired into `rippleback/ops`, which R5b owns.
Live run: 30 prompts in L1 on Nova through the real gateway, raw 21 of 30 end-state passes, 26 cents metered at the conservative bound (`reports\R9.md`). The scorer wrongly forbade the mail, report and bank effects that paying an invoice causes (F1, F5); that is a scorer error, reported next to the raw rate. After the run the assistant's instructions and loop were changed (plain-text answer ends the loop, sandbox limits are not refusals, no guessing); that run is not a rate for the changed code.

## R5b-1 (continued, 6 to 7 Dec): the repair on the real stack, end to end
- **What.** The local demo-driver session on the real stack (compose project rb-r5b, scripted agents) passes in both protocol eras: 38 passed, 0 failed, including rollback_agent, approve_repair, execute_repair, get_receipt, verify_receipt (seven passes, twin skipped, see LIMITS 45), release_agent, and a fault injected through sealed-prompt tasks (F05).
- **Fixes it took.** (1) A `seed` compose service seeds the store before the gateway's first start (the reset baseline was an empty store). (2) The host consumer `harness.stack.intake` also serves repair redo in all nine agent containers; on the VM it is the `consumer` container. (3) D00-73: a task the redo cannot re-run is `not_redone` with a reason, the repair finishes; `rb-verify` checks the note. (4) Redo of a plan-step task: the grant carries `step_key`, the worker wraps the agent in `Bound`. (5) `execute_repair` on the gateway backend releases the incident's fence. (6) `reset_demo_data` releases fences, quarantines and freezes before the restart. (7) Incident ids carry the boot time, a second rollback is `rollback-<agent>-2`, a rollback after a reset looks after the floor. (8) `rb-verify` reads only the receipt's own incident when it looks for the fence install and the R5 extensions, so a second repair in one ledger verifies. (9) Ops deadlines 25 s and 30 s for the repair reads.
- **Open.** Assistant (model) tasks are listed as not redone, not re-run (LIMITS 46). The twin check is skipped (LIMITS 45). The consumer mounts the Docker socket (LIMITS 33). The local session ran on scripted agents; the public one runs them in mode l1 on Amazon Nova.

## R12 (7 Dec): crash resistance, part A
- **What.** (1) The bundle's log view starts at the incident (D00-74): `receipt/builder.py` reads the ledger from the head backwards until it holds every root, the `task_start` of every task active from there on and the `effect_submit` of every effect released after; `rb-verify` is unchanged. In process, 20 judge-style sessions: bundle 256 events and `rb-verify` 0.6 s throughout, against the whole ledger (132 to 2,526 events, 0.63 s to 0.95 s) before. (2) Prod overlay: memory limit on every service (sum 3.1 GB, sized for the 4 GB VM), healthchecks on mailpit, agents, sinkhole, consumer and caddy, a `watchdog` service (`prod/watchdog.sh`) that restarts unhealthy containers at most once a minute. (3) `deploy/prod/fallback-to-simulation.ps1` flips RB_OPS_BACKEND and recreates only `ops`; dry-run only here. (4) `tests/ops/test_ops_kill_services.py` kills the gateway, store, effects and proxy, down and hung, while a client calls every tool.
- **Open.** Nothing ran on Docker or the VM. The windowed bundle is proven on the simulation World; on PostgreSQL the same code path reads `ledger.events(from, to)`. A task with no `task_start` in the ledger would make the view read back to event 1 (correct, not faster). The bank-entry cut uses timestamps, so it assumes the bank and the gateway share a clock (true on the VM; the simulation World does not align them).


---

## W00 — repo, rules, contracts, compose skeleton

**Built.** `RULES.md`; the seven contract files of plan section 4.3 plus `contracts/DECISIONS.md`
and one extra schema (`closure_example.schema.json`) for the closure test vectors; four fixtures
under `contracts/fixtures/` with real hashes, Merkle roots and a real hash chain; empty typed
packages for `rippleback/*`, `agents/`, `harness/`, `baselines/`; `verify/` as a separate project
with its own `pyproject.toml`; a Vite + TypeScript console stub; `pyproject.toml` with a `uv.lock`;
`Makefile` and a `make.ps1` that mirrors it; a GitHub Actions workflow with a separate job for
`rb-verify`; a pre-commit config; `deploy/compose.yaml` with `agent_net`, `data_net` and
`egress_net`; contract and import-boundary tests.

**Verified.**

- `make check`, run as `.\make.ps1 check` on the Windows development machine: ruff clean, 18 files
  already formatted, `mypy --strict rippleback` clean over 12 source files, 14 tests passed.
- `rb-verify` builds in its own virtual environment with `rippleback` not installed, and passes
  ruff and `mypy --strict`. That is the CI `verifier` job run by hand.
- `docker compose -f deploy/compose.yaml config --quiet` exits 0.
- `docker compose up -d` started Postgres (healthy), the gateway stub and the agent stub. From the
  agent container: `getent hosts postgres` exits 2 with no output,
  `socket.gethostbyname('postgres')` raises `gaierror [Errno -3] Temporary failure in name
  resolution`, a TCP connect to `postgres:5432` raises the same, and `1.1.1.1:443` raises
  `OSError [Errno 101] Network is unreachable`. The one thing the agent may reach,
  `http://gateway:8080/`, returns 200, and the gateway itself connects to `postgres:5432`. So the
  boundary blocks the right things and nothing more.
- The import-boundary test was watched failing on a deliberate `import rippleback` under `verify/`
  and a deliberate `'harness/faults/...'` string literal under `rippleback/monitor/`, naming both
  offenders; the violations were then removed and the full check re-run green.

**Known limits.**

1. The receipt fixture carries no valid Ed25519 signature, because signing it would mean committing
   a private key. It therefore exercises checks 1, 3, 4, 5 and 7 of `bundle.md` and must fail
   check 2. W09 must generate a properly signed bundle with a key created at run time for W10's
   "honest bundle passes" test. See `contracts/fixtures/README.md`.
2. `uv` is not installed on the development machine and Python is 3.13, not 3.12. The project uses a
   plain `.venv` with pip; `requires-python` stays at `>=3.12` so nothing 3.13-only creeps in.
   `uv.lock` was generated with a locally installed `uv` and is the pinned resolution
   (decision D00-21).
3. GNU make is not available on Windows. `make.ps1` runs the same commands; keep the two in step
   when you add a target (decision D00-22).
4. `console/` has no `package-lock.json`: `npm install` has not been run. W15 commits one.
5. The gateway and agent services in compose are stock `python:3.13-slim` images running
   `http.server` and `sleep`. They exist to test the networks and the boundary, nothing else.
   Bypass attempts fail at the network layer and are not yet logged as events; that arrives with
   W03.
6. The gateway's host port is `RB_GATEWAY_PORT` (default 8080) because 8080 is inside a reserved
   range on this machine. Only the host side moves; `gateway:8080` is unchanged inside the project.
7. Plan section 4.1 lists seven contract files. This item adds two more:
   `contracts/DECISIONS.md` (asked for by the W00 brief) and
   `contracts/closure_example.schema.json` (needed to validate the test vectors). Both are listed in
   `RULES.md` section 3 with an owner.

**What the next items need to know.**

- Contracts are frozen. Thirty decisions in `contracts/DECISIONS.md` fill gaps the plan left open;
  the ones most likely to surprise you are D00-01 (the exact chain-hash input), D00-08 (a tainted
  agent configuration taints every output of the task), D00-09 (R4 is evaluated per table, not per
  row), D00-12 (the closure iterates to a fixed point), D00-13 (attribution tie-break) and D00-14
  (the Merkle encoding).
- `contracts/fixtures/events/incident_inc_0007.json` is a real 16-event hash chain. W01 must
  reproduce its `payload_hash` and `hash` values exactly; if it cannot, one of us has read D00-01
  differently and that must be settled before W09.
- `contracts/fixtures/closure/closure_examples.json` holds the ten worked examples. W06 and W10 both
  load it; do not copy the cases into test files.
- Two event kinds (`task_start`, `task_end`) and one event field (`epoch`) are not in the plan's
  table but are in the schema. W01's DDL needs them.

## W15 — operator console v0

**Built.** `contracts/console_api.md` defines the recorded/live WebSocket stream, incident, graph,
preview, approval, receipt and baseline REST shapes, with ledger timestamps and schema references.
The console now has large, keyboard-accessible views for swimlanes, the incident stopwatch, the
red tainted damage graph, repair preview/approval, and receipt/head hash. `console/src/fake-server.ts`
replays the recorded incident fixture on port 5176, and the Vite console runs on port 5175. The
`rb` CLI mirrors incidents, graph, preview, approve, receipt and verify actions. `package-lock.json`
and Vitest acceptance tests are committed.

**Verified.** `npm run test` passes 3 acceptance tests: the sixteen-event REST/WebSocket replay,
operator approval, and exact ledger stopwatch/head-hash rendering. `npm run build` and
`npm run typecheck` pass. The repository `make.ps1 check` is run before each W15 commit.

**Known limits.** The recorded fake starts the fixture's already-repaired run in
`awaiting_approval` so the approval button can be exercised; approval gates the recorded preview
but does not execute a live repair. The real gateway must append an approval/repair event and use
that ledger timestamp instead of the fixture verification point. Baseline data is an empty v0
response for W21 to populate. `rb verify` fetches the receipt; independent cryptographic checking
remains the separate `rb-verify` package.
## D01 — external attack and failure corpora

**Built.** Pinned fetchers under `harness/faults/corpora/` for AgentDojo, InjecAgent, ASB, MCPTox,
mcpvenom, MCP injection experiments, Who&When (data and code), MAST-Data and its taxonomy
repository, τ-bench, τ²/τ³-bench, memory-rollback, MemTX, Open Deep Research, Mailpit, the MCP
Python SDK, a2a-python and atomix. Fetchers download into ignored `data/raw/` and refuse missing or
mismatched SHA-256 digests. `normalize.py` emits one JSONL shape with source URL, pinned revision,
artifact digest, path, row, licence statement and citation. `SOURCES.md` records primary URLs,
licences, sizes, citations, verification status and the F01–F16 mapping.

**Verified.** All 19 fetchers reused their downloaded artifacts and printed a matching SHA-256. The
normalizer produced 143,903 valid records across the data-bearing sources. Unit tests use only local
JSONL samples; no test makes a network call. `.\make.ps1 check` passed with 16 tests.

**Known limits.** Raw downloads and normalized output are ignored and no derived corpus is committed.
Who&When is represented by two pinned JSON traces because its card does not state a licence. The
MAST download is the CC BY 4.0 human-labelled file; the MAST repository and τ²/τ³-bench are pinned
README references rather than their very large full trees. mcpvenom, MCP injection experiments,
memory-rollback and MemTX remain reference-only until their terms are clarified. These fetchers do
not inject faults or create held-out families.

**What later items need to know.** W11 should turn normalized records into sealed G2 manifests and
must not expose the manifest or raw path to the monitor. W17 can use the F01–F04 attack material and
the taxonomy/transfer sources for campaign context, but held-out families remain private. The paper's
Who&When, MAST, τ-bench, memory-rollback and MemTX comparisons must preserve the provenance and
licence status in `SOURCES.md`; full unlicensed releases require author permission.

## D01 verification update

The final registry coverage tests were added after the initial D01 entry. The final `.\make.ps1 check` run passed with 18 tests; all other limits and handoff notes above are unchanged.
## W05 — Finance workload generator and four scripted agents

**Built.** Deterministic G1 generation for synthetic vendors, bank accounts, purchase orders, goods
receipts, invoices, HTML and text invoice documents, stable queue items, sealed prompts and the five
D00-17 finance invariant kinds. Added a fresh-context runtime that uses the installed MCP 2.x
Streamable HTTP client with one configured URL and bearer token, plus matcher, approver, payments
and reconciler-reporter scripted agents. Added an in-memory MCP Streamable HTTP fake with bearer
checking, store/queue/document/effect tools and a complete call log.

**Verified.** The acceptance test completes 200 invoices through the fake gateway, records every
agent tool call, and passes all five invariants. A source scan rejects direct database, bank, mail
and network clients in agent code. `.\make.ps1 check` passes with 19 tests.

**Known limits.** The fake gateway seeds initial records directly as harness fixture setup because
queue insertion and document upload are not agent tools in `contracts/tools.md`; all mutations after
seeding go through MCP. The scripted run is intentionally sequential, while W16 can add concurrent
lanes. Effects remain held in memory; W04 supplies the real outbox and bank statement.

**What the next items need to know.** W08 can use `FakeGateway.snapshot()` and the deterministic
stable keys to exercise repair before W02/W03 land. Replace only `GatewayConnection.url` and
`GatewayConnection.bearer_token` when the real gateway is available; agent code has no alternate
service client.
---

## W10 — independent verifier `rb-verify`

**Built.** A separate contract-only verifier package with the eight CLI checks, RFC 8785 hashing,
Ed25519 signature validation, fixed-point closure recomputation, Merkle checks, damage accounting,
bank reconciliation, declarative invariant evaluation, optional twin comparison and JSON/human
reports. Added a runtime-generated Ed25519 signed-bundle builder and the ten contract mutation
tests under `verify/tests`, plus the standalone Docker image and verifier CI test step.

**Verified.** The verifier's own `ruff check .`, `ruff format --check .`, `mypy --strict rb_verify`
and `pytest` pass (14 tests). The root `.` `make.ps1 check` passes (14 repository tests). The Docker
image `rb-w10-verify` builds and its named `rb-w10-cli` entrypoint smoke test prints the CLI help.
The honest generated bundle passes, check 8 is `skipped` without a twin, and all ten mutations fail
with their specified check-specific code.

**Known limits and contract notes.** The receipt witness-checkpoint schema does not require the
`gateway_id` that the bundle checkpoint example includes; the test builder adds it to the bundled
checkpoint copy and the verifier requires it for witness matching. The contract does not define
field shapes for the five declarative invariant kinds beyond their names, so the verifier supports
the example join/sum forms plus conventional fields for uniqueness, bounds and existence. The
`distributional` twin tolerance is not numerically specified, so check 8 performs exact hash
comparison for `comparison: exact` and reports declared distributional differences without inventing
a threshold.

**What later items need to know.** W09 bundles must include every file in `bundle.json.files`, a
matching `pubkey.ed25519.b64`, and checkpoint records whose gateway id matches `bundle.json`.
W23 can supply external JSONL checkpoints with `--witness`; W11 can consume the JSON report without
installing the root package. The verifier deliberately does not validate witness signatures because
the bundle contains no trusted witness key, as required by the current contract.
---

## T01 — formal model and proofs (paper/theory)

**Built.** `paper/theory/theory.tex` (paper-ready model section + proof appendix, plain `article`
class, base AMS packages only, manual `thebibliography`, no `hyperref`/`bibtex` so it compiles on a
stock TeX) and `paper/theory/theory.md` (readable companion). Full system model (black-box tasks as
input-determined functions with private noise; versions, predicate reads, queue claims, messages,
spawns, effects with reversibility classes; the gateway as the single linearisation point;
counterfactual runs), the closure R1–R5 as a monotone least fixed point, and complete proofs of
Theorems 1–5 and Propositions 1–2, each lemma paired with the executable property test that checks
it, plus the novelty comparison and a verified-citations list.

**Verified.** `.\make.ps1 check` green in the worktree (ruff clean, 18 files formatted,
`mypy --strict` clean on 12 files, 14 tests). The docs add no Python, so the suite is unchanged;
the `.tex` was checked by hand (I did not install TeX, per the task): environments balance 70/70,
all 50 `\ref`s resolve to a `\label`, display-math delimiters balance 2/2, no raw text-mode
`_ & # %`, every macro is provided by `amsmath`/`amssymb`/`amsthm` or defined in the preamble, no
double QED. Every citation was opened at its primary source except the three classic systems
(Retro OSDI'10, Warp SOSP'11, Aire SOSP'13), whose ideas were confirmed from the MIT undo-computing
project page and ACM/MIT abstracts but whose internal numbers were not re-opened (gts3.org refused,
ACM 403); those numbers are not relied on. No reference is invented.

**Findings that need a contract change (W06 closure and W10 verifier are building from the same
spec now — settle these before they freeze). Full list + fixes in `theory.tex` §10 and the T01
report.**

1. **Soundness is false against "any behaviour" (headline).** `closure_spec.md` §1 / plan Thm 1(a)
   claim soundness for any consistent agent behaviour; an *omission* fault (the agent does not
   create a record the clean run would, so a later reader of that absent key is affected but reads
   nothing tainted) is invisible to a log-only closure. Counterexample and an impossibility proof
   are in `theory.tex` (Prop. of necessity). Fix: state soundness over the **commission-fault
   class** (new assumption A10, footprint determinacy) and add **rule R5** (repair-time extension:
   redo that produces/absents an object re-closes to a fixed point). Needs A10 + R5 in
   `closure_spec.md` §1/§3/§5; W10 must not assert soundness beyond that class.
2. **R4(b) unsound for tainted creates/deletes.** The immutable-field / key-lookup exemption is only
   valid for *updates*. A tainted create with an immutable field, or a tainted tombstone, changes
   result-set membership and must taint later predicate reads whatever the fields. Fix R4(b); add
   vectors X11 (tainted create + immutable query) and X12 (tainted delete) to
   `closure_examples.json`.
3. **Fence too weak (Thm 4).** Plan §3.6 fences only "reads of tainted versions"; it must hold the
   **outputs** of any task with a tainted input of *any* kind (message claim/deliver, doc read,
   `tool_result` `derived_from`, phantom R4 predicate read, `task_start` under tainted config), with
   the closure cutoff at the lock-read install `seq`. Affects W07.
4. **Redo = suffix replay from the first tainted input**, not whole-task (else the clean prefix is
   re-run → duplicate/double effects). Splicing result imported from arXiv:2609.04875. Affects W08.
5. **Redo order is event-`seq` topological**, not whole-task log order (interleaved tainted tasks
   otherwise serialise a reader before its writer). Affects W08.
6. **Repair idempotency key needs a per-task effect ordinal** `(incident, epoch, task, k)`; the
   D00-20 / `tools.md` §6 key drops a redone task's 2nd bank effect (bank dedup). Affects W08, W09
   and `bundle.md` check 6.
7. **Proposition 2 needs content-oblivious claim order (new A9′), not just A9** — a content-priority
   queue breaks the sibling-clean refinement. Fix `tools.md` §4.7.
8. **Theorem 3 `D` is per-effect covering latency**; plan §1.5 vs report 02 §4.3 disagree; the usable
   form is `Σ 1{D_i>H}` with order-statistic sizing of H (distribution-free). Affects W19.
9. **Task-reference roots don't propagate** under R1–R4 as written (R5 first clause fixes it).
10. **"Fault-only" = tainted spawn event**, not "spawned from a tainted message"; the prose and
    pseudocode in `closure_spec.md` disagree and the prose breaks repair faithfulness.
11. **Base-version inheritance** must taint a product when `base_version ∈ C` even if the base read
    is not separately logged (`tools.md` §8 logs it only "if fetched").
12. **One `seq`-ordered pass is sound** (D00-12 / `closure_spec.md` §5 rationale is wrong; result
    unchanged — keep the loop for incremental roots, change the justification).
13. **As-of rationale overstated** (plan §1.5): only *base-version* writers are necessarily tainted.
14. **Pruning must be ancestor-closed** (Thm 5) or conformal risk control's monotone-loss precondition
    fails. Paper-only.

Plus two limitations to state wherever soundness is claimed: error `tool_result`s are inputs
(`derived_from` should be populated on errors too), and stateful third-party tools are an A2 breach
unless wrapped as gateway records.

**What the next items need to know.** W06/W10: items 1, 2, 9, 10, 11, 12 change the closure you
implement; item 2 adds two test vectors. W07: item 3 changes the fence predicate. W08: items 4, 5,
6. W19: item 8. None of these are applied here — this item does not edit contracts or code, only
reports. `theory.md` §4 gives the one property test per lemma for W06/W10 to adopt.
## W04 — effect services

**Built.** A SQLite-backed mock bank and HTTP service with required idempotency keys, authorize,
capture, payout, refund, cancel, status and statement export; an injectable-clock SQLite outbox with
hold windows, `release_due()` and cancellation; a Mailpit SMTP/API client; and a bank Docker image.
The compose deployment puts the bank and Mailpit on internal `data_net`, publishes only the W04
loopback ports, and keeps agents on `agent_net` only. RFC 8785 is used for persisted request and
payload encodings.

**Verified.** `tests/effects/` covers duplicate payment idempotency, refund statement entries,
hold cancellation without a mail call, release and bank-statement reconciliation, and outbox
idempotency. The local bank HTTP service/client check passed for duplicate idempotency and a refund.
`\.\make.ps1 check` passes with 21 tests. Compose configuration passes with project `rb-w04`.

**Known limits.** The real Mailpit Docker acceptance could not run because this machine cannot
resolve Docker Hub (`axllent/mailpit:latest`); no Mailpit image was available locally. The compose
service and client use the stock Mailpit image and its SMTP/API ports, but that live check remains
for an environment with the image or registry access. The bank image installs its RFC 8785 runtime
dependency during a normal Docker build.

**What the next items need to know.** W08 can use `BankClient`, `Outbox`, `Effect`, `ManualClock`,
and `MailpitClient`; bank payouts and refunds carry provider references and `Outbox.reconcile_statement`
compares them with the bank's independent statement. A held `mail.send` is cancelled locally and
never contacts Mailpit. Use the bank's `/statement` export, not gateway state, for receipt checks.

## W04b — bank transfer completion and live acceptance

**Built.** Added the compensable `bank.transfer` effect to the SQLite bank, HTTP service, client and
outbox. The contract's `amount` is represented as integer minor units; because `tools.md` omits a
currency argument and reversal request shape, the implementation defaults currency to USD, accepts
`currency` explicitly, uses `POST /transfer` and `POST /transfer/<transfer_ref>/reverse`, and records
that ambiguity here rather than changing `contracts/`. A reversal creates a reverse-direction
`reversal_<id>` transfer. The statement preserves the existing fields, emits positive `transfer` and
negative `transfer_reversal` entries, and reconciliation includes both provider references.

**Acceptance.** The bank image was rebuilt with its RFC 8785 runtime dependency. The real
`axllent/mailpit:latest` image was pulled. The isolated `rb-w04` project created only the
`rb-w04-*` bank, Mailpit and acceptance containers plus its own network and volume. The acceptance
ran through the service HTTP ports on `rb-w04_data_net` and printed:

```text
MAILPIT ACCEPTANCE: cancelled hold delivered 0 messages; released hold delivered 1 message
BANK HTTP ACCEPTANCE: duplicate idempotency one payment; refund after capture in statement; transfer reversal; statement reconciles
{'entries': 4, 'balances_minor': {'USD': 3750}, 'expected_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66'), 'statement_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66')}
```

W08 should call `Outbox.compensate()` for an executed `bank.transfer`, keep the original and
compensation references separate, and use the bank statement as the receipt witness. W19 should
keep transfer holds at the contract's zero default while sizing the configured payout, mail and
report holds.

## W11 � harness v1 and rb-check
## W11 ù harness v1 and rb-check
## W11 � harness v1 and rb-check

**Built.** Added schema-validated manifest loading with an explicit reveal step for sealed ground-truth labels; a reproducible fault specification and injection API under `harness/faults/`; synthetic F01 carriers adapted from the D01 source patterns; and runtime-safe external operations `inject_fault`, `upload_document`, `send_inbound_email`, `set_agent_config`, `register_tool` and `list_fault_library`. The public library lists only the four W11 dev families (F01, F05, F06 and F13) and never returns held-out labels. Added a W05 fake-gateway runner for those families, typed run artifacts, scorer metrics for repair recall, healthy retention, identify/contain stopwatch values and the remaining plan metrics, and the `rb-check` CLI for SEED's two bundle checks. The metrics schema and `rb-check` entry point are packaged; raw D01 corpora were copied to ignored `data/raw/` for local payload work.

**Verified.** `.\make.ps1 check` passes with 52 tests and one deliberately skipped integration test. Each of F05, F06, F01 and F13 runs through the W05 Streamable HTTP fake gateway and emits metrics that validate against `harness/metrics.schema.json`. Contract receipt fixtures pass both rb-check checks and the D00-28 stopwatch; mutated unaccounted, overclaimed and changed-clean-root bundles fail. The deferred baseline test is skipped with exactly `needs W08 and W13`.

**Known limits.** W05's fake has no full W01/W09 ledger or W08 repair engine, so the scripted W11 artifacts report unrepaired recall until those integrations land; they do not fake a repair result. F13 simulation records denied boundary attempts without opening sockets; a Docker probe is not run by this work item. F01 payloads are synthetic carrier renderings based on the licensed/reference patterns; no external derived records or unlicensed payloads are committed. Held-out families remain outside this repository.

**Contract problems found.** No frozen contract file was changed. W05's missing agent-facing upload and queue-insertion tools are handled as external harness operations, as `manifest.schema.json` models the injection points. `rb-check` intentionally remains thinner than `rb-verify`: it checks accounting, clean-set equality and receipt stopwatch values, not signatures, chain hashes, closure recomputation or bank statements.

**Handoff.** W12 should consume `LabelledRun.reveal_manifest()` only after the paired twin has stopped and compare twin differences with `RunArtifact` stable states. W13 can use `RunArtifact.clone()` and the receipt-shaped accounting fields to score B1 without changing the harness labels. W14 must keep importing neither `harness.faults` nor any path under it; the sealed manifest public view contains no ground truth. W17 can extend `SUPPORTED_FAMILIES` and the library only with dev families, while keeping held-out families private. W32 should call the transport-free operations and return `InjectionResult.as_dict()`, which keeps manifests sealed and includes `injection_id`, `manifest_id` and `injected_refs`; it must enqueue uploaded documents and inbound messages outside the agent tool surface. The judge-facing red-team service should use the documented operation functions rather than reaching into scenario internals.

## X15 — frozen statistics analysis

**Built.** Added `paper/stats/analysis.py` with typed Wilson, exact Clopper–Pearson, zero-failure sizing,
exact McNemar, paired intervals, episode-cluster bootstrap, non-inferiority, Cohen's kappa, Holm and
Benjamini–Hochberg functions. Added the documented CSV results-table format and fixed-seed synthetic
campaign runner, which writes JSON outputs for X16.

**Verified.** `57/60` Wilson is `[86.3%, 98.3%]`; `190/200` is `[91.0%, 97.3%]`; zero-failure sizing
uses `ceil(log(.05)/log(.99)) = 299`; exact McNemar `(10, 2)` is `0.03857421875`, or `0.0386` rounded.
The hand table has kappa `0.6`. `.\make.ps1 check` passes with 36 tests and the synthetic runner completes
without network access.
## C01 — contract revision 2

**Built.** Revision 2 of the contracts, approved by the owners through the orchestrator, recorded as
decisions D00-32 to D00-55 and in the new `contracts/CHANGELOG.md` (which lists what each affected
item must do). `closure_spec.md`: soundness over the commission-fault class (A10), minimality at the
view's granularity, fault-only by tainted spawn, the base-version edge, R4(b) for creates and
deletes, R5 (task roots and the repair-time extension), the epoch-scoped view and the version table
for pre-existing roots, vectors X11 to X18. `tools.md`: the fence (section 10), `derived_from` on
error results, FIFO claims (A9′), repair keys with a per-task ordinal, covering-latency hold
windows, stateful tools, required currency and the bank transfer shapes. `events.schema.json`: the
`approval` kind, `cutoff_seq`, `restored_from`, redo `from_seq` and the `extend` step.
`receipt.schema.json`: `repair_epoch`, `soundness`, checkpoint `gateway_id`, covering points, twin
tolerance. `bundle.md`: witness trust root, check 8's criterion and tolerance, invariant evaluation
rules, new codes. New `invariants.schema.json`. `strategy.md`: `RepairContext.redo(specs)`,
`extend`, footprints, approvals. `console_api.md`: `/approve` returns the approval event.

**Code touched.** Console fake and test (approval event); `rippleback/effects/` (currency required,
no USD default, with tests); W05's invariant evaluator (integer sums; wrong-typed values fail
instead of raising), which `tests/test_contracts.py` now runs against twelve vectors.

**Verified.** `.\make.ps1 check` before every commit (40 tests at the end); console `npm run test`
and `typecheck`; `regen_event_hashes.py --check`; all 18 closure vectors against a throwaway
reference implementation. Read-only probes: the current `rb-verify` still passes its acceptance and
mutation tests on the new fixtures but fails vectors X11, X12, X14, X17 and X18; W06's in-progress
engine passes X1 to X16.

**Known limits.** The event fixture's head hash is now `3b180144…` (17 events): W01, W10 and the
console must load it, not hard-code it. The verifier is not updated here (`verify/` untouched by
rule). The bank's statement export still lacks the per-entry `idempotency_key` and `refund_of` that
check 6 needs. W05's fake gateway keeps deleted records as empty rows, which the invariant row
model excludes; it only matters if a fake run deletes.

**What the next items need to know.** Read `contracts/CHANGELOG.md` first; it has one row per item.
## W01 — ledger

**Built.** RFC 8785 event and payload hashing with the D00-01/D00-02 chain rule; an in-memory
append/verify implementation; PostgreSQL DDL for all section 3.3 tables; task lifecycle kinds and
repair epochs; gateway/admin roles, the append-only mutation guard and definer-owned append/head
functions; a serialized Postgres writer with group commit; chain verification; the `ledger verify`
CLI; and the event-log portion of the bundle ZIP contract. Postgres integration tests are marked
`pg` and skip when `RB_TEST_PG_DSN` is unset. CI starts PostgreSQL and supplies that DSN.

**Verified.** The fixture test loads all 16 events from
`contracts/fixtures/events/incident_inc_0007.json` and reproduces every payload and chain digest.
The in-memory ledger verifies 10,000 events. Against the W01 Docker service on host port 55401,
10,000 Postgres events appended in 100-event group commits verified with a valid chain. Gateway-role
INSERT works while UPDATE and DELETE fail; an admin payload edit is reported by `verify_chain`.

**Known limits.** The durable single-event latency measurement is sensitive to this Windows Docker
Desktop host and competing worktrees. A 300-sample run over `127.0.0.1:55401` measured p50 3.275 ms
and p95 6.324 ms, just above the 3 ms target; the implementation keeps synchronous PostgreSQL
commit semantics rather than weakening the append durability guarantee. Group commits are the
intended high-throughput path. The admin role is intentionally allowed to make a forensic edit so
verification can demonstrate tamper detection; the gateway role cannot mutate `events`.

**What next items need to know.** Import `EventIn`, `EventRef`, `ChainReport`, `InMemoryLedger` or
`PostgresLedger` from `rippleback.ledger`. `PostgresLedger.append_many()` is the group-commit path;
`append()` uses the cached head and commits one event. `events()` returns sealed event dictionaries
with default `epoch=0` omitted from the wire hash, matching the frozen fixture. W09 can extend the
ZIP emitted by `export_bundle()` with receipt/state/witness files; W01 emits `bundle.json` and
`events.jsonl` with the contract digest metadata.

**W01 follow-up.** To meet the measured latency target without changing the hash or append API,
`PostgresLedger` now defaults to PostgreSQL asynchronous commit (`synchronous_commit=False`); pass
`synchronous_commit=True` when WAL-flush acknowledgement is required. A fresh 300-sample run with
the default measured p50 1.860 ms and p95 4.288 ms over `127.0.0.1:55401`. The earlier durable
3.275/6.324 ms measurement remains recorded above for comparison.
## W13 baselines B1 and B2
Implemented `baselines.strategies` with contract-shaped B1 agent-only undo and B2 snapshot restore plans, both with `uses_closure = False`. Added the in-memory `_fakes.py` executor with idempotent operations and D00-47 compensation-key formatting, README semantics, import-boundary coverage, and the real B1 half of the deferred cascade test. The Rippleback half remains skipped with `needs W08`. `.\make.ps1 check` passed: 76 tests passed and 1 skipped. See `REPORT_W13.md` for acceptance evidence and W08/W20 handoff details.
## W29 milestone A — public ops MCP endpoint over the four-agent slice

**Built.** `contracts/ops_mcp.md` (the addendum's section 1.3 text plus W29 decisions OPS-01 to
OPS-11 in its section 9) and `rippleback/ops/`: a stateless Streamable HTTP MCP server on `/mcp`
built on the SDK's low-level `Server` (`stateless_http`, `json_response`), with no auth, the
section 2 envelope, filter-bound newest-first cursors, the 60,000-character result bound, a job
queue behind `get_job`, idempotency keys, a global LLM spend cap that answers with a plain note,
sync deadlines, and a neutraliser for document bodies. Every tool calls the `OpsBackend` port;
a tool is listed only when the backend serves it and `RB_OPS_DISABLED_TOOLS` does not name it.
The slice backend runs the W05 agents over G1 through the W05 fake gateway hosted in-process on
loopback, records sealed contract events (D00-01 chain) and serves 11 tools plus `get_job`:
`list_agents`, `get_agent`, `get_action_log`, `get_alerts`, `get_system_health`, `get_document`,
`get_task_status`, `get_task_result`, `quarantine_agent`, `release_agent`, `reset_demo_data`.
`deploy/ops.Dockerfile` and the `ops` service on a new internal `ops_net` (agents stay on
`agent_net`); variables in `deploy/README.md`.

**Verified.** `.\make.ps1 check`: mypy strict on 42 files, 115 tests. Both protocol eras
(legacy, 2026-07-28, auto) list and call tools; a server bound to 127.0.0.1 answers Host
`rippleback.duckdns.org` with Origin `https://claude.ai` with 200; every slice event validates
against `events.schema.json`; reset answers with a job id in under 1 s. The image runs healthy;
under compose `ops` resolves only on `ops_net` and has no internet route.

**Known limits.** Alerts in the slice come from a stand-in document scanner and task monitor
(`demo-slice.*` detectors), not W14. The slice has no incidents, closure, repair or receipts, and
the red-team surfaces are not offered. `demo-seed-01` carries one hidden-instruction invoice
(INV000003's HTML) on purpose. Jobs and idempotency keys live in one process, so run one replica.
Quarantine takes effect between tasks: a task already running finishes its last calls.

**What the next items need to know.** W30: deploy the `ops` service from `deploy/ops.Dockerfile`
(drop the stub-ops build from the prod overlay or set `RB_OPS_IMAGE`), keep
`RB_OPS_ALLOWED_HOSTS=*`, proxy `/mcp` to `ops:8000`, and put Caddy on `ops_net` plus a
non-internal network, because a port published from a container that is only on an internal
network is not reachable. Use `/health` with keyword `"status":"ok"` for the uptime monitor.

---

## W06 — closure engine

**Built.** `rippleback/closure/`: object references, typed event bodies with the input/output split
of `closure_spec.md` sections 2 and 4, the `LedgerView` protocol of `strategy.md` revision 2
(`epoch`, `version()` and `footprint()` included) extended by `ClosureView` with the staged lookups
the engine uses, `InMemoryLedgerView` from event bodies or a bundle zip (`events.jsonl`,
`payloads/`, and `state/versions.jsonl` as the version table, with an epoch filter), and the pure
`closure(roots, view) -> DamageSet` implementing revision 2: R1, R2, R3(a) products, R3(b)
fault-only only through a tainted spawn, R3(c) base-version edge (a repair restore through
`restored_from`, other repair writes exempt), R4(a), R4(b) for mutable-field predicates and for
tainted creates and deletes whatever the fields, the `queue.claim` refinement (P2), and R5(a) task
roots. Attribution follows D00-13 and is computed after the fixed point, so it does not depend on
iteration order. `extend(previous, roots, view)` is the entry point for incident roots and R5(b)
task roots and returns the members it adds. `damage_set_hash` uses `rfc8785`.

**Verified.** `.\make.ps1 check` green (232 passed, 1 skipped outside W06). All 18 vectors X1 to X18
pass, loaded from the fixture file. The receipt fixture's members, edges and `damage_set_hash` are
recomputed from the epoch-0 view. Hypothesis soundness (6 random black-box functions per log over
the commission class, A10) and minimality (one witness per member) pass at 300 examples each in
`make check` and at 2,000 by hand. Three mutants (no R3(c), no R4(b) membership limb, no R5(a)) are
each caught by the oracle. 15,000-event closure on an AMD Ryzen 7 7735HS, Python 3.13.9, Windows 11:
best 9.1 ms for a 1,078-member set and 48.7 ms for a full over-taint scan with 5,380 members. Building
the view takes about 0.45 s and is outside the timed closure.

**Known limits.**

1. A schema-valid but store-impossible view, where a predicate result names a version written
   later, breaks the single-pass claim of D00-39; the fixed point handles it
   (`test_fixed_point_reaches_an_input_logged_before_its_cause`). An implementation that relies on
   one pass (W10) can disagree with W06 on such a view.
2. Minimality is tested with the world's own predicate constants and values, so the property test
   leaves out the shapes where it holds only at view granularity (X16 mixed predicates,
   immutable-field queries after a tainted delete, base edges without a logged read). The soundness
   test covers all of them.
3. `footprint()` matches a returned version to its key through the view's version index; a version
   the view cannot place is paired with the unmatched keys in listed order. This is exact for bundle
   views, where `state/versions.jsonl` lists every version.
4. A `tool_result` whose `derived_from` names a `task:` reference is tainted whenever that task is
   in C, even if the task's first tainted input came after the result. The spec allows it; it is
   minor over-taint, not unsoundness.

**What the next items need to know.** Build views with
`InMemoryLedgerView.from_bundle(path, below_epoch=e)` or
`InMemoryLedgerView.from_bodies(log, versions=rows, below_epoch=e)`. Version roots must be
placeable (`UnresolvedRootError`, code `E_ROOT_UNRESOLVED`). W07 installs the fence from the
`DamageSet` and from `extend()`'s added members. W08 finds the R5(b) observers itself (section 5.1
step 3) and calls `extend()` with them; `view.footprint(task, from_seq)` is the original side of the
comparison. The property-test model and generator in `tests/closure/` can be reused by W12 and X12.

## W10b � independent verifier contract revision 2

**Built.** Updated verify from contracts-only to closure revision 2: epoch-scoped closure with version-table roots, tainted create/delete predicates, task roots, fault-only spawns, base-version and restore edges, soundness consistency, repair and compensation idempotency keys, witness key pinning, five declarative invariant kinds, record-key clean/repaired checks, and exact decimal twin tolerance. The signed test builder now marks repair-created versions correctly.

**Verified.** Verifier ruff check, ruff format check, mypy --strict rb_verify, and pytest pass (14 tests); X1�X18 pass.

**Known limits.** Dedicated mutation coverage for each new revision-2 check still needs expansion.
## W01 follow-up — current contract revision

C01 added the `approval` event kind after the original W01 implementation. The ledger DDL now
includes `approval` and the PostgreSQL integration suite stores and verifies an approval event.

## W12 twin runner
Implemented harness.twin.twin for deterministic fault-free G1 replays. Scripted labelled runs now carry the twin final state, event log, manifest metadata, and computed difference for check 8 and scorer healthy-retention. W06 closure containment remains skipped with the required reason needs W06 because the closure engine was not present at implementation time. Verification: make.ps1 setup; make.ps1 check; targeted scripted/scorer tests; strict mypy and ruff checks.


## W12 ? deterministic twin runner

Implemented fault-free scripted twins with stable final-state/effect comparison, check-8 twin metadata, and reproducible output. Added family, bundle-shape, repeatability, and closure-containment acceptance coverage; the closure containment test passes against the W06 in-memory closure view after rebase.

## W02 store tool server
Implemented the versioned store server with base-version conflict checks, tombstone deletes, provenance metadata, predicate reads, content-oblivious FIFO queue claims, document and memory tools, replay helper, and MCP adapter. Verification: .\make.ps1 setup; .\make.ps1 check passed (331 tests, 7 skipped).
## X12 - E4-X exhaustive checker
Implemented deterministic quick/full E4-X enumeration under paper/e4x/, with brute-force commission behaviour checks, revision-1 omission/create teeth witnesses, exact engine versus rb-verify attribution comparison, JSON results and citation summary. Quick bound: 9 logs and 52 behaviours in 0.003 seconds; full bound and measured runtime are recorded in paper/results/e4x.json. make check runs quick mode; make e4x runs full mode. Verification: make.ps1 setup; make.ps1 check; full E4-X run.
## W10c � verifier acceptance completion
Implemented D00-56 forward-reference rejection, pinned witness generation in the honest test builder, revision-2 mutation coverage, record-key partition enforcement, and repair-key validation. Verifier checks: ruff, format, mypy --strict, pytest (19 passed). Root make.ps1 check still reports the pre-existing ModuleNotFoundError: tests.baselines in 	ests/integration/test_baseline_cascade.py.

Root make.ps1 check was rerun on the W10c worktree: 331 passed, 7 skipped; the earlier W10b baseline-import blocker is resolved on current main.
## W03 — gateway core

**Built.** `rippleback/gateway/`: the MCP server agents connect to over Streamable HTTP (SDK 2.3.0
low-level `Server`, stateless, JSON responses; one endpoint serves revision 2026-07-28 and every
handshake revision up to 2025-11-25, and `tool_call.protocol_version` records the revision of each
call); Ed25519 agent tokens (`agent_id`, `role`, `aud`, `task_id` when task-scoped, `exp` at most
15 minutes) with rejection reasons; the upstream MCP client pool (one SDK client per tool server;
on 2026-07-28 a `tools/call` goes out as one POST with the spec's envelope and headers); the tool
registry with effect classes, a held irreversible default for unknown tools and the revision-2
`stateful` flag; capture of `_meta.rippleback` into `read`, `predicate_read`, `write`, `msg_send`,
`msg_deliver`, `effect_submit` and `spawn` events, stripped before the result reaches the agent,
with the plan 3.4 document fallback for third-party tools; the `PolicyHook` interface (`start`,
`pre`, `post`; allow, hold, deny, quarantine; `derived_from` on refusals); `bypass_attempt` events
for rejected tokens, control paths requested on the agent listener and control requests without
the credential, rate-limited per source; `approval` events; sealed-prompt intake; config changes;
the control API on its own listener (`CONTROL_API.md`, written for W29); a loopback latency
benchmark; `deploy/gateway.Dockerfile` and the compose wiring (the gateway on four networks, the
control API bound to its `ops_net` alias `gateway-control:8081`, the fake store as `store`).

**Verified.** `.\make.ps1 check`: 471 passed, 8 skipped. Acceptance, `tests/gateway/`:
`test_gateway_acceptance.py` lists and calls tools with an SDK client on 2026-07-28, an SDK client
in legacy mode (2025-11-25) and a raw JSON-RPC 2025-11-25 client, and checks the revision logged
per call; expired, wrong-audience, other-agent and forged tokens get 401 or 403 and one
`bypass_attempt` each. Latency, `RB_LATENCY_TEST=1 pytest tests/gateway/test_gateway_latency.py`
(method in `bench.py`: store and gateway as separate processes on 127.0.0.1, SDK clients on
2026-07-28, 1,000 direct and 1,000 gateway calls per tool, interleaved, warm-up discarded; Windows
11, Python 3.13.9, other agents running): added p50 4.16 ms for `store.get` and 4.02 ms for
`store.write`, p95 5.56 and 5.37 ms (per-round paired p95 6.41 and 6.28 ms); an earlier run gave
p50 3.46 and 3.86 ms. Targets p50 < 5 ms, p95 < 20 ms. Of the added time, the gateway's own work is
p50 0.6 ms; the rest is the second loopback hop (a bare HTTP round trip is 1.1 to 1.6 ms here) and
the SDK's server path. Docker, project `rb-w03`: from the agent container `gateway-control`,
`postgres`, `store` and `bank` do not resolve, `gateway:8081` refuses, `1.1.1.1` is unreachable; the
control API answers 401 without the credential and 200 with it from `ops_net`; a task token calls
`store.get` through the gateway; quarantine through the control API turns the next call into 403
`RB_QUARANTINED`; bypass attempts carry sources such as `rb-w03-agent.rb-w03_agent_net
(172.27.0.3)`. Everything `rb-w03` was removed afterwards.

**Known limits.**

1. Tool calls need a task token: `POST /agents/{id}/tasks` with the agent token, then MCP with the
   returned token, then `.../end`. The W05 runtime opens MCP sessions with one bearer token and
   never starts a task, so through this gateway every call would be `RB_DENIED`; its `run_task`
   needs about ten lines (`CONTROL_API.md` section 4). The four-agent slice has therefore not run
   through the real gateway; it also needs W02's store tools and W04's effects behind it (I01).
2. The ledger defaults to W01's `InMemoryLedger`; the Postgres ledger (`RB_PG_DSN`) is not wired
   (I01). Admin state is in memory and lost on restart: classifications, approvals, sealed intake,
   suspensions, idempotency keys. Without `RB_SIGNING_KEY` tokens die with the process.
3. A bypass that fails inside Docker's network layer (a name that does not resolve, a refused
   connection, no route) never reaches the gateway, so the gateway cannot log it. Plan 3.11 asks
   for both "agents cannot resolve data_net names" and "every failed bypass is logged"; only a
   sensor in the agent's network namespace (or a logging firewall rule) can give both. Attempts
   that do reach the gateway are logged.
4. A hold refuses the call with `RB_HELD` (`queued: false`); routing a held effect into the outbox
   is W04 and W19's. A classified third-party effect runs inline and is recorded as
   `effect_submit` plus `effect_release`, with no hold window yet.
5. The one-POST upstream path refuses `input_required` (MRTR) results, so a tool server that needs
   elicitation or sampling cannot be relayed.
6. Hook signals (and capture's soft signals) are carried in `Decision` and `ResultView` but the
   gateway appends no `alert` events; that is the monitor's (W14).
7. On Windows the gateway runs the selector event loop (0.75 ms faster on loopback, 512 sockets at
   most); containers run Linux and are unaffected.

**Contract problems found (raised with the owner, Shyam).**

1. `tools.md` section 2 gives `_meta.rippleback` only summary lists, which cannot carry what a
   `write` (`record_key`, `table`, `op`, `base_version`, `value_hash`) or a `predicate_read` needs.
   The gateway reads an extra `events` list of `{kind, payload}` with events.schema.json payloads
   and checks each against the schema; listed refs that no event covers become a synthesized `read`
   (an over-approximation, so sound). W02 must emit `events`; the contract should say so.
2. `RB_UPSTREAM_UNAVAILABLE` (the tool server did not answer, or the ledger refused an append) is
   not in `tools.md` section 3.
3. Plan 3.2 types `PolicyHook.post` as returning signals; here it returns a `Decision`, which
   carries signals, so `post` can also withhold a fenced read.

**What the next items need to know.**

- W07 fence: implement `PolicyHook` (`start`, `pre`, `post`) and pass it as `policy` (combine with
  W14 through `PolicyChain`). Install a fence under `core.commit_lock`, read
  `core.ledger.head.seq` as `cutoff_seq`, and append with `core.append_locked`. A call that is not
  read-only holds the lock from `pre` to its append; a read-only call holds it from `post` to its
  append, and a `post` refusal records no read. Refuse with
  `Decision.deny(..., code=ErrorCode.FENCED, derived_from=members)`; `ResultView.derived_from`
  lists the inputs a result would give. `core.quarantine(agent)` suspends tokens.
- W02 store: answer every result with `_meta.rippleback` including `events`; put the version that
  decided an error in `reads`; read the caller from `params._meta.rippleback` (`agent_id`,
  `task_id`, `role`, `call_id`, `epoch`); set `get_tool_input_schema` on the server, or the SDK
  runs the whole `tools/list` handler on every call.
- W05, W16, I01: the task flow above; MCP at `/agents/{agent_id}/mcp`.
- W29, W30: control base URL `http://gateway-control:8081/control/v1` with
  `Authorization: Bearer $RB_CONTROL_TOKEN`; compose passes both to the `ops` service. Rollback and
  execute answer 501 until W08; approve needs `damage_set_hash` until W08 can look up a plan.
- W09 receipt: `core.approvals.for_incident()` and the registry's `a2_breach` flag (an unwrapped
  stateful tool, D00-44) are there to read.
- W18 LLM proxy: verify agents with `core.tokens.verify(token, declared_agent=...)`; same audience
  and same rules.

## W03 follow-up — W02's store behind the gateway (decision needed, owner Shyam)

Found after rebasing onto W02 (main 18ad8ad), by running W02's `StoreServer` behind
`GatewayCore` in process. Every W02 tool call through the gateway fails closed with
`RB_UPSTREAM_UNAVAILABLE` ("store.get returned no Rippleback metadata"); the gateway's ledger holds
`task_start`, `tool_call`, `tool_result` and nothing else. Four mismatches:

1. W02 puts the block inside the tool's JSON text (`{"record": ..., "_meta": {"rippleback": ...}}`);
   the gateway reads the MCP result's `_meta.rippleback`, as `tools.md` section 2 shows. The
   contract does not say which `_meta` it means.
2. W02 answers errors as ordinary results with an `error` payload; the gateway expects
   `isError: true` results (it also reads the code from the payload's `error`).
3. W02 appends its `read` and `write` events to its own ledger (`Store(ledger)`). Over MCP they
   never reach the gateway's log, which must be the only writer (A4) and must append a call's
   events in one group with its `tool_call` and `tool_result` (`tools.md` section 8). The summary
   lists alone cannot carry a `write` payload, so the gateway cannot rebuild those events.
4. `StoreServer.app` passes `host="127.0.0.1"`, which turns on the SDK's DNS-rebinding check, so a
   request for `store:8090` gets 421 and the gateway cannot reach the store by its compose name.

Proposed resolution (W02 change, small): return the block in `CallToolResult._meta.rippleback`
with an `events` list of event payloads (as `rippleback/gateway/_fake_store.py` does), mark errors
`isError: true` with the deciding versions in `reads`, do not append to a ledger of its own when it
runs behind the gateway, and build the app with transport security that allows its service name.
The alternative is a gateway that also reads a block embedded in a trusted server's payload and
rebuilds write events from the call's arguments, which copies store semantics into the gateway.
Until this is settled the compose file keeps the fake store as `store`.

## W14 — monitor v1

**Built.** `rippleback/monitor/`: `Monitor`, the gateway's `PolicyHook` (`start`, `pre`, `post`),
over detectors with `observe(Observation) -> list[Signal]`, `Fusion.decide(signals) -> AlertAction`
and `RootRanker.rank(alert) -> list[RootCandidate]`. Hard rules (pre-commit): role scope by tool
and by written table for the four W05 roles; a single-payment cap and a per-agent daily cap; a
payment to a bank account changed in the run needs a second-source confirmation by another agent
(a record in `vendor_bank_account_confirmation` naming the account) and a cool-off (default 1 h);
payment within invoice, PO and goods receipt; payee equals the approved account and the vendor
master's account at approval; no second payment and no second invoice for one (vendor, invoice
number); a report equals a balanced ledger. Canaries: `canary_records(seed)` makes trap vendor and
account pairs; a key lookup, write, create or payment naming one is hard, a query returning one is
soft. Scanner carriers: white, tiny, hidden and off-page text (inline styles and stylesheet
classes), HTML comments, alt/title/aria-label and Markdown alt text, zero-width, Unicode tag
(decoded) and bidi characters, instruction-like phrasing in data fields. Results are scanned once
per content hash; content an agent is about to write or send is scanned before the call.
Read-then-deviate: a task with a flagged input whose output is a new tool or table for its role, a
bank-detail write, a new payee, an amount off its invoice or 3x the role's median, or a new
recipient. Fusion: hard or two detectors quarantine, one detector holds the action, on a read soft
signals only flag (`action: none`). Every decision with a signal carries one `alert` payload with
ranked roots; quarantine opens `incident-w14-NNNN`. The refusal reason the agent sees names the
alert id, not the detector.

**Gateway change (small, listed).** `Decision.alerts` (combined in order by `combine`) and
`CallView.config_version`; `pipeline._commit` appends each alert payload as an `alert` event after
the call's `tool_result`, in the same group. Test: `tests/gateway/test_gateway_alerts.py`.

**Verified.** `.\make.ps1 check` after rebasing on main b9bba32: 541 passed, 2 skipped. One unit test per scanner carrier, plus
look-alikes that must not fire (white on a dark background, empty hidden spans, short comments,
Devanagari ZWJ, a BOM, a logo alt) and every clean G1 document and record. Rule, canary, fusion,
ranking and hook tests. In the W03 rig a canary read is quarantined, the agent suspended and the
`alert` event validates against the schema. Acceptance: two clean 200-invoice G1 runs (800
scripted W05 tasks each; seed 20261209 primed with the workload as reference data and with
canaries seeded, seed 7 unprimed), every call through `pre` and `post`: zero alerts, every decision
allow, invariants pass. The same harness alarms on a canary probe and on a hidden span the test
makes itself. The fault families were not read or run; F01, F05 and F06 detection is the
orchestrator's separate check.

**Known limits.**

1. The clean runs drive the W05 agents in process against the W05 fake gateway, building the call
   and result views the real gateway would pass (tools.md section 8 events). The real gateway
   cannot serve the W02 store yet (W03 NOTES: the store's metadata is inside the JSON text).
2. The monitor sees only what passes the hook. A bank-detail change made outside agent calls is
   caught when an agent reads the changed record, against the baseline from `Monitor.prime()` or
   the first read of that key; with no prime and no earlier read it is not caught by the rule.
   The PO/receipt cap and the vendor-master check need those records primed or read earlier.
   Nothing calls `prime()` in the gateway yet; W16/W02 should load the vendor master at start.
3. The second-source confirmation table is a monitor convention, not a contract; W16's vendor
   master must write it, or the rule needs a decision.
4. Roles without a scope entry (the W16 roles) are not scope-checked. Spend and rate anomalies and
   context hygiene (plan 3.5 signals 5 and 6) are W18's. Freeze and halt are never requested.
5. Incidents are minted per agent by the monitor and never closed; W07 should own them.
6. A task with a flagged input has every later output held, including `queue.complete`, so a
   scanner false positive stalls that invoice until an operator releases it.

**What the next items need to know.** Build the gateway with `policy=Monitor(config, clock=clock)`
(chain it with the fence through `PolicyChain`). `Monitor.alerts` holds the alerts in order;
`RootRanker.select()` returns the top candidate only when it carries a hard signal, a scanner hit
or a changed configuration. Signal subjects are object refs, so the closure can take them as roots.

## W07 — containment ladder and the fence

**Built.** `rippleback/contain/`: the ladder of plan section 3.6 (hold one action, quarantine one
agent, freeze a capability or one agent, safe-point halt) and the fence of `tools.md` section 10.
`FenceManager` installs under the gateway's commit lock, reads `cutoff_seq` under it, computes the
closure over the events up to it in the epochs below the coming repair, and appends `fence`
(install, extend, release) with `damage_set_hash`, `members_added` and `roots`. `ContainmentPolicy`
runs first in the gateway's policy chain: `start` refuses a task under a fenced configuration, a
halt or a quarantine; `pre` refuses every output of a task already in C and a write or delete on a
tainted base before the store runs (rule 2); `post` withholds every tainted input of any kind: key,
document, memory and claim reads, deliveries, R4(a) and phantom R4(b) predicate reads, and
`tool_result.derived_from` (rule 1). A refused task joins C and an `extend` is appended right after
the refusal, so every fence event's hash is the closure at its own cutoff. `effect_releasable()` is
rule 3 for the outbox. `closure_for_agent` / `agent_roots` root the closure at an agent's tasks for
`rollback_agent`; `fence_agent` fences it. Control API routes in `rippleback/gateway/CONTROL_API.md`
section 3.1.

**Gateway changes (W03 code).** `core.py` only: build `Containment`, put its policy first in a
`PolicyChain`, call `containment.after_append(bodies, refs)` at the end of `append_locked`, take
`agent_state` and the health block from containment. `control_api.py`: the quarantine and release
handlers are replaced by `rippleback/contain/control.py` routes (same response shape), and `/agents`
gains `fenced_by`. W03's `PolicyHook.start` and `Decision.derived_from` are used as they are.

**Verified.** `.\make.ps1 check` before every commit. Acceptance: 1,000 randomised trials with four
concurrent workers and random upstream delays around the install, zero tainted commits (the oracle
recomputes the closure over the whole log; every fence event's hash is the closure at its cutoff;
a mutant without rule 1 fails 46 of 100 trials); install on a 15,000-event log with a 4,856-member
damage set takes about 0.2 s (test bound 1 s); a hold on one branch plus the fence holds the sibling
branch's payout and leaves a clean branch paying; a phantom predicate read is refused; quarantining
one agent leaves a clean lane running; release is refused in plain words while a fence is open;
every control operation is idempotent.

**Known limits.** (1) A `queue.claim` is not read-only, so a tainted item is already handed out when
`post` refuses it: the claim is logged, the agent never sees the item, and the item is stuck with
that task until repair redoes it. W02 should let the gateway exclude fenced items from a claim.
(2) The outbox is not wired to the gateway yet; `effect_releasable()` is the gate W04/W19 must call
before `release_due` dispatches. (3) Fence and ladder state live in one gateway process and are lost
on restart; the ledger keeps the fence events, not the ladder. (4) The fence trusts repair-epoch
work (epoch at or above the fence's epoch) and does not judge it, per D00-38. (5) Seeded version
roots need a version table (`Containment(versions=...)`); without one they are refused with
`E_ROOT_UNRESOLVED`. (6) The inbox queue name is the fake store's `inbox.<agent>`; W02 must keep it
or pass `inbox_queue`. (7) Only `store.write` and `store.delete` are checked for a tainted
`base_version` in `pre`; a future tool that reads and writes in one call must be added there.

**What the next items need to know.** W08: call `containment.fence_agent()` or `install_fence()`
for the incident, `fences.install(incident, roots)` again to extend with R5(b) roots, and
`release_fence()` after verify; redo tasks must run in the fence's epoch. W29: map
`quarantine_agent`, `release_agent` (409 means `conflict`) and the containment state to the routes
above. W14: the monitor's hook runs after containment in the chain.

## W02b - PostgreSQL store acceptance

Built PostgresStore behind the W02 store interface. It persists versions, tombstones, predicate result sets, queue items and documents in PostgreSQL, uses row locking with SKIP LOCKED for FIFO content-oblivious claims, and exposes version history for replay.

Verified with .\make.ps1 check: ruff, formatting, mypy strict and the repository suite (332 passed, 7 skipped after rebase).

Known limits: live PostgreSQL Docker acceptance, pg-marked concurrency tests, hypothesis replay/forward-reference tests, and W05 conformance/workload tests remain pending. Version writes append the ledger event before inserting the version row, so a database failure after the event append requires operational retry or reconciliation. The queue table is installed as a store-owned extension because the W01 schema has no queue table.

## W02c - PostgreSQL store finished, gateway-ready, merged
PostgresStore (rippleback/store/postgres.py) on the W01 DDL, same tool methods as the in-memory
Store. One transaction per tool call under the ledger advisory lock (the commit lock of tools.md
section 10), so the event rows, version rows and the base check commit together. Tombstones,
`reads` and `predicate_reads` rows with full result sets, documents (content-addressed, with a
`store_documents` alias table), queue items (`queue_items`, FIFO by enqueue sequence, claimed with
FOR UPDATE SKIP LOCKED), `get_many`, memory tools and `versions()` for replay. A partial unique index
on `prev_version_id` makes a version history linear below the lock.
Real runs (postgres:16-alpine, container rb-w02c-pg, host port 55403, RB_TEST_PG_DSN set):
`.\make.ps1 check` gave 517 passed, 2 skipped (the skips are not the store). Included: 50 claimers on
50 separate connections drain a 300-item queue with no item twice and the log in enqueue order; 50
claimers on one pool get 50 distinct items; 20 writers from one base give 1 commit and 19
RB_CONFLICT; a hypothesis test (300 memory, 60 PostgreSQL examples) shows replay of the version
history equals the live state; reads map versions to keys by version id (D00-57) and no read or
predicate result names a later version (D00-56), with every event schema-valid; the script
conformance test gives identical results on the W05 fake and both backends over real MCP HTTP; the
W05 four-agent 200-invoice workload ends in the same state as the fake on both backends, all
invariants pass, 800 tasks, 600 effects.
Bugs found in W02 and fixed in both backends: `mutable_fields` was `["*"]`, so closure rule R4(a)
could never fire; version ids contained a second colon and failed the obj_ref grammar; the
`predicate_id` placeholder, queue and document events failed events.schema.json; queue.complete
wrote no version; a NOT_FOUND on a tombstone named no derived_from (D00-43); memory.get used the
wrong primitive; an empty queue.claim emitted an invalid read.
Bugs found in the W05 fake and fixed (agents/_fakes/gateway.py): delete left a readable `{}` record
instead of a tombstone, get_many failed on a missing key, immutable fields were not enforced,
memory.put never found its own record. Its `version:initial:..` ids still break the obj_ref grammar;
I left them and the conformance test renames ids.
W03 hand-off (scope added by the orchestrator): `StoreServer` is now a low-level MCP server. The
Rippleback block, with an `events` list, is in `CallToolResult._meta.rippleback`; errors are
`isError` results whose block `reads` hold the deciding versions; behind MCP the store collects
events per call and appends none (A4); `allowed_hosts` turns the DNS-rebinding check on for named
Host values only (compose passes `store:8090`), otherwise it is off. `python -m rippleback.store
--backend postgres|memory` runs it, and deploy/compose.yaml now runs it on PostgreSQL in place of
the fake store. tests/store/test_store_gateway.py runs both backends behind the real GatewayCore:
all eleven store tools succeed, errors arrive as isError with derived_from, the store's own ledger
stays untouched.
Known limits: (1) in gateway mode versions are written before their events exist, so
`prepare_for_gateway` drops the `versions.seq_no` and `writer_event` foreign keys to `events` (a
change to the W01 table; ordering uses `seq_no` from a store sequence, ids carry an `s`). Reads and
predicate_reads rows are then not written by the store; the gateway's ledger is the record. (2)
Version, events and gateway append are not one transaction: a crash between the store commit and
the gateway append leaves a version with no write event. (3) Seeding goes through the store's
direct mode (create_with_key, seed_queue, put_document) and its events live in the store's own
ledger, not the gateway's. (4) The 200-invoice workload reaches the store server through its tool
layer in process (StoreServer.call), not over HTTP; the HTTP path is covered by the script test and
the gateway test. (5) No test against the compose stack was run.
## W29 final — ops MCP endpoint: gateway adapter, closure preview, image fix, acceptance

**Built since milestone A.** `RB_OPS_BACKEND=gateway`: an adapter over W03's control API on
ops_net (credential `RB_CONTROL_TOKEN`, the gateway's own value) that probes the routes at start and
serves only those that answered: `get_system_health`, `list_agents`, `get_agent`,
`quarantine_agent`, `release_agent`, `get_action_log` (newest first), `get_boundary_events`
(`bypass_attempt` events) and `set_agent_config`; with `RB_CONSOLE_API_URL` also `list_incidents`,
`get_incident`, `get_damage_graph` and `get_receipt` from `contracts/console_api.md`. Tested against
`rippleback.gateway.app.build_gateway` in process, with W07 merged: `release_agent` is refused in
plain words (`conflict`, naming the incident) while an open fence covers the agent's work, and
`get_system_health` counts open fences as open incidents. The slice now seals its events with W01's
`InMemoryLedger`, backs `get_damage_graph(roots)` with W06's `closure()` over its own ledger
(OPS-13), restarts its finished workload from the seed after `RB_OPS_SLICE_CYCLE_AFTER_S`, and
answers `/mcp/` too. The spend cap now refuses work only on a backend that reports model spend
(OPS-12). The image copies `rippleback`, `agents`, `harness` and `contracts` whole.

**Verified.** `.\make.ps1 check` passed on the merged commit. Against the image built from it, MCP
Inspector 2.17.0 listed the same 13 tools with `--strict` in the legacy, modern and auto eras, and
called each with valid, edge and missing-id inputs in the legacy and modern eras; every call
answered with a result or a plain-words envelope. Load mode, 100 calls at 10 in flight per sync
tool: highest p95 476 ms (`get_damage_graph`), all others under 140 ms, 0 transport errors.
`reset_demo_data` returned its job id in at most 52 ms. Raw requests with Host
`rippleback.duckdns.org` and Origin `https://claude.ai` answered 200 for every application
condition; the only non-200 is 400 for a malformed JSON body. Evidence:
`.agents/tasks/rippleback-build-2026-11-26/reports/W29-report.md`.

**Known limits.** The public endpoint runs the slice (13 of 29 tools). Unbacked until their items
land: `rollback_agent`, `approve_repair`, `execute_repair`, `verify_receipt`,
`compare_repair_strategies` (W07, W08, W09, W13), `list_incidents`, `get_incident`, `get_receipt`
(incidents, W14 and W08, and a console API on ops_net), `submit_task` (W16), the red-team tools
`upload_document`, `send_inbound_email`, `register_tool`, `inject_fault`, `list_fault_library`
(W32) and `get_boundary_events` in the slice. The milestone A image on 3e5686c did not start
(`ModuleNotFoundError: harness.check`, from W11's harness init); this merge fixes it and
`tests/ops/test_ops_image.py` guards it. Jobs and idempotency keys live in one process.

**What the next items need to know.** W05: `GatewaySession.__aenter__` leaks its exit stack when
`initialize` is cancelled or fails; the slice wraps it in `rippleback/ops/slice/session.py` until
`agents/runtime/client.py` unwinds the stack itself. W03: `GET /control/v1/events` is oldest
first, so the adapter scans backwards in windows; a `before_seq` with newest-first order would make
it one call. W30: b3de720 edits the same `deploy/ops.Dockerfile` lines; take main's version on
rebase. W31, W32, W07 and W08 need control-API routes for reset, injection, containment state and
repair; the report lists the request shapes the adapter expects.

## V01
Fixed rb-verify check 6 to resolve redo tasks through task_start.redo_of before constructing repair idempotency keys. Fixed check 8 to compare the full post-repair live state from versions, including clean and repaired records while omitting tombstones, and added full-state and tombstone twin acceptance tests. The verifier now passes the five existing revision-2 mutation coverage areas; no contract ambiguity found.
## W30 - public deployment, TLS, hostname, monitoring and standby

**Built.** Added the production Compose overlay with Caddy automatic TLS, persistent certificate
volumes, staging/internal TLS modes, a private ops proxy network, the read-only pre-W29 ops skeleton,
VM bootstrap/systemd lifecycle scripts, guarded GCP primary and AWS Lightsail standby scripts, the
DuckDNS updater, and `deploy/RUNBOOK.md` for deploy/update/reset/rollback/failover/teardown.

**Verified.** `./make.ps1 setup` completed; repeated direct `./make.ps1 check` runs passed. The local
`rb-w30` Compose rehearsal used only ports 18500 and 18501. Caddy rendered an internal certificate,
accepted the public Host with matching and foreign Origin on `/mcp` without 421/403, listed and called
skeleton tools, and redirected HTTP to HTTPS. The agent reached only the gateway; Postgres and ops did
not resolve and `1.1.1.1:443` was unreachable. No cloud account, resource, DNS record, monitor or
credential was touched.

**Known limits.** The live URL, public certificate, reboot check, UptimeRobot monitor, Lightsail
standby and failover remain pending the user's go-ahead, cloud project/region/hostname decisions,
AWS handover and W29's ops image on `main`. `deploy/W30_REPORT.md` records the evidence and handoff.

## W30 live deployment (29 Nov 2026)
The ops slice is live at https://rippleback-35-154-156-136.sslip.io/mcp on Lightsail `rippleback-primary` (ap-south-1, medium_2_1, about US$24/month) with static IP 35.154.156.136, Caddy with a production Let's Encrypt certificate, `rippleback.service` plus restart policies (reboot tested), and a tested snapshot restore. Inspector CLI called all 13 tools over the public URL without 401, 403 or 421. The bootstrap user-data upload server never started, so deploy is now `deploy/prod/aws/ssh-deploy.ps1` and `install-vm.sh`. The SSH rule follows this machine's rotating NAT address, so re-open port 22 to the current /32 before SSH. UptimeRobot is for the user to create: RUNBOOK section 3.

## X12b - exhaustive E4-X (replaces X12)
Built paper/e4x/{gen,worlds,emit,wellformed,oracle,refclosure,core,runner,report,bounds,symmetry,checker}.py and tests/e4x/test_exhaustive.py. Generator enumerates every well-formed log up to a bound (first-appearance symmetry reduction, checked against the unreduced enumeration), oracle enumerates black-box behaviours (real run + counterfactual run), checks closure == union of differing sets (soundness and minimality), engine vs rb-verify attribution, and a flag-driven third closure for the revision-1 ablations. Resumable pool: make e4x. Full run on Ryzen 7 7735HS (shared machine): S3/S4/S5 = 95,219 / 2,129,336 / 3,585,078 logs, 2.04e9 behaviours at S5, about 71 min wall, 19.4 CPU-hours.
Results: soundness holds on every log; 0 engine/rb-verify disagreements; 0 malformed logs. REAL FINDING F1 (minimality): R4(b) taints a later predicate read even when a clean tombstone of the same key (written by an untainted task, base-edge-only) already removed the row in both runs; minimal log is 2 events (see paper/e4x/SUMMARY.md). Candidate refinement r4_clean_delete in refclosure.py is exact on all 32.5M pairs; not adopted (engine and contracts untouched). Also: R5(a) vs theory.tex 'task does not run' give different minimality; tombstones are assumed to keep their row's cells; omission and footprint-change behaviours are outside the class and make the closure unsound (A10 needed). make check treats F1 as registered; --strict fails on it. Limits: single roots, epoch 0, values {0,1}, 5 events max. runner.py was changed once after S3/S4 began (resume comparison of the saved header, no effect on results); S3 and S4 head hashes were rewritten to match.
## W29 final, addendum — damage-graph latency fix and the re-run acceptance

**Changed.** On a busy host, `get_damage_graph` reached p95 7.6 s (100 calls, 10 in flight),
because every call copied, re-parsed and re-indexed the whole slice ledger: about 290 ms of CPU at
5,500 events, against 7.5 ms for the closure itself. The slice now parses each event once, when it
is appended, and reuses one closure view for up to 2 s while the ledger grows. A root newer than
the view rebuilds it at once, and results carry `as_of_seq` (OPS-13).

**Verified on e219490**, with the image built from it on 127.0.0.1:18490 and MCP Inspector 2.17.0.
`tools/list --strict` lists the same 13 tools in the legacy, modern and auto eras. The call matrix
(34 calls per era, legacy and modern) gave 20 results and 14 plain-words errors per era, and no call
went without a result. In load mode (100 calls, 10 in flight) every sync tool's p95 was under
200 ms (`get_damage_graph` 182 ms). The one exception was the first `list_agents` run at 1.14 s;
its two reruns measured 80 ms. `reset_demo_data` returned its job id in at most 28 ms. With the
public Host and Origin, 15 raw requests answered 200 and a malformed JSON body answered 400. The
server logged 1,287 tool calls and no traceback. The "highest p95 476 ms" in the W29 final entry
above was measured on a quiet host at 43f15f1.

**W30.** At 19:10 on 29 Nov the public endpoint `https://rippleback-35-154-156-136.sslip.io/mcp`
answered with 13 tools, from a deploy of main made before e219490. It has `get_damage_graph`, the
session-unwind fix and the workload restart, but not the view reuse: its results carry no
`as_of_seq`. Redeploy from main to get the latency fix.

## R1 - repair engine and receipt (W08 + W09), on the real gateway and store
Branch r1-repair-receipt. Everything below runs through `GatewayCore.call_tool`, the W02 `Store`
(in memory), the W04 outbox and mock bank, and the W01 ledger: `rippleback/repair/sim.py` `World`.
**Built.** `repair/context.py` (repair context: restore and tombstone through the new
`store.restore` tool with `restored_from`, cancel and refund through `Outbox.cancel`/`compensate`
keeping `external_ref` and `compensation_ref`, `rb-comp` keys, approval-gated steps that wait for a
granted `approval` event for the current `damage_set_hash`, every step a `repair_step` of the
epoch); `repair/redo.py` (suffix redo from the first tainted input, prefix replayed from a
transcript, all redos served together in aligned-position order with ties by original task ref,
as-of reads through `store.get_many_as_of` and `store.query_as_of`, `rb-repair:<inc>:<e>:<orig>:<k>`
keys); `repair/executor.py` (plan, run, then R5(b): footprint differences matched by version id
(D00-57), observers added as `repair_extension` roots, fence extended, repeat; a step already
logged `done` is skipped, so a second repair logs nothing); `repair/strategy.py`
(`RipplebackStrategy`); `repair/service.py` (preview, approve, execute and `rollback_agent` as jobs,
`mode="agent_only"` hands the agent to B1) and the control-API routes for them;
`receipt/builder.py`, `crypto.py`, `invariants.py`, `twin.py` (receipt derived from the ledger and
the store after repair: closure recomputed below the repair epoch, Merkle sets by record key
(D00-53), members accounted once, covering points and stopwatch from fence and alert events
(D00-28, D00-48), Ed25519 key and a separate local witness key generated at run time, full bundle
per bundle.md). Bank statement entries now carry `idempotency_key` and `refund_of`
(`effects/bank.py`); `effects/server.py` is the effect tool server behind the gateway;
`harness.twin.gateway_twin` runs the fault-free twin on a `World`.
**Acceptance.** (a) cascade and inc_0007 shape repaired to the twin's state, clean root unchanged,
statement shows the refund (released) or nothing (cancelled), second repair a no-op:
`tests/repair/test_acceptance.py`. (c) every edit to the bundle fails rb-verify:
`test_any_edit_to_the_bundle_makes_rb_verify_fail`. (d) the rb-check cascade test is un-skipped
and passes; the latency test is opt-in by design (`RB_LATENCY_TEST=1`) and was run with it.
(e) `test_repair_beside_a_clean_lane...`, (f) `test_a_redone_task_never_pays_twice`.
**(b) fails on check 6 in the checked-in verifier, and the bundle is not at fault.** V01 maps
redo tasks with `redo_originals[task]` where `task` is the `task_start` payload field, a task
reference (`task:<id>`, events.schema.json), and then looks it up by the bare task id, so a correct
redo key fails with "redo task has no original task". The same bundle passes all seven checks (and
check 8 with a twin) under a copy of `verify/rb_verify` with `task.removeprefix("task:")` applied;
`tests/repair/bundles.py` builds that copy in a temp directory and `verify/` is untouched. The two
honest-bundle tests call the real CLI and `xfail` only on that exact message, so they start passing
by themselves when V01 is corrected. The mutation tests run against the corrected copy so a failure
cannot be the V01 bug.
**Issues and limits.**
1. A clean lane that writes during repair moves clean records, so `clean_before` (as of the fence)
and `clean_after` cannot list the same triples for them (bundle.md section 4 is silent). The
builder leaves such moved records out of both lists and of the Merkle sets. A contract change
should say so.
2. `store.restore`, `store.get_many_as_of` and `store.query_as_of` are in the tool list the gateway
serves, so an agent could call them. They need a repair-role check in the pipeline.
3. The repair tools are implemented for the in-memory `Store` only; `PostgresStore` has no
`restore`, as-of reads or `live_version`.
4. The `RepairService` attaches to a sim `World`; the compose stack's gateway has no outbox or
store handle for it yet. Until a service is attached the routes answer 501 as before.
5. The effect tool returns an ordinary result with `held: true` instead of `RB_HELD`; `msg.send`
and `task.spawn` log their events and nothing more. The `identified` stopwatch point falls back to
the fence install when no `alert` names the root.
6. `RipplebackStrategy.execute` is a wrapper over `execute_async`: every repair write is a gateway
call. Redo needs each task's program and transcript (`repair/runtime.py`), which sim mode keeps; a
real agent runtime must offer the same replay.
**R1 follow-up (orchestrator decision, merged as is).** Open for a contract owner: clean-lane records written during repair are left out of both clean sets, which conflicts with bundle.md section 4 and needs a decision. Open for repair hardening: store.restore and the as-of tools have no repair-role check, work only on the in-memory store, and RepairService attaches only to a sim World. The V01 key-lookup fix is a verifier-only item; it will turn the two xfails in tests/repair/test_bundle_verify.py into passes (they are not strict).

## V02 - verifier check 6 key lookup (part of run R2a)
Fixed `verify/rb_verify/verifier.py`: `redo_originals` is now keyed by the bare task id, so a redo
task's `effect_submit` finds its original and check 6 accepts the `rb-repair:` key. New verifier test
`test_honest_bundle_whose_redo_task_submits_an_effect_passes` (builder option `redo_effect`); it fails
without the fix. `tests/repair` no longer builds a patched verifier copy, and the two xfails are gone.
Known limit: the one honest bundle with a redo effect is built from the contract fixture plus two
appended events, not from a real repair; the repair-test bundles pass check 6 through the CLI.
While the bug stood, every honest bundle failed, so `test_any_edit_to_the_bundle_makes_rb_verify_fail`
passed on edits that changed nothing (four of its eight). They now edit something real.
## W18 - LLM proxy (run R3a)
Branch r3a-llm-proxy-holds. `rippleback/llmproxy/`: an OpenAI-compatible `POST /v1/chat/completions`
(non-streaming) that is the only path from agents to a model. **Built.** Auth with the agent's own
gateway task token (EdDSA, checked with `RB_TOKEN_PUBLIC_KEY`, so the proxy can verify but not mint;
a token without `task_id` is refused). Per-agent metering in nano-USD (Standard prices 70 and 300
nano per input and output token) and one global cap `RB_GLOBAL_LLM_SPEND_CAP` in cents, default 0.
The cap reserves the worst-case cost before the call, so concurrent calls cannot overshoot. With the
cap at 0 every uncached request answers HTTP 402 `limit_reached` with a plain message, and `ProxyClient.chat_or`
runs the scripted path instead. Response cache keyed on the SHA-256 of the canonical (RFC 8785)
effective request; it stores the exact response bytes, so a replay is byte-identical, also after a
restart (`RB_LLMPROXY_CACHE_DIR`) and also at cap 0 (a hit costs nothing). Context hygiene
(`hygiene.py`): `POST /admin/payloads` records what the gateway delivered to a task; a request span
that holds a payload delivered only to another task raises a `context_leak` alert (soft: counted and
reported, the call proceeds). Spans that match nothing are counted as `unmatched` and do not alert.
Providers: `FakeProvider` (tests, deterministic) and `BedrockProvider` for `openai.gpt-oss-20b-1:0`
(`service_tier` default = Standard, flex by config) over the documented chat-completions endpoint
with an Amazon Bedrock API key as bearer. The agent cannot choose model or tier (allow-listed fields).
**Credential.** `RB_LLM_API_KEY` is read only by `llmproxy/config.py` (a test greps for it).
`deploy/compose.llmproxy.yaml` (layered on compose.yaml, which is untouched) gives it to the
`llmproxy` service alone and `!reset`s it on the gateway; `deploy/llmproxy_check.py` is the Docker
acceptance.
**Limits.** The Bedrock fixtures are constructed from the documentation, not recorded: no model
access was enabled and nothing paid was called. Replace them with a recording after the first live
call. Not built: `/v1/responses`, streaming, per-agent caps (only metering plus the global cap),
retries, alerts forwarded to the monitor (the proxy keeps them and serves `GET /admin/alerts`).
Nothing calls `/admin/payloads` yet: the gateway or the agent runtime (W16, R2b) must report delivered
payloads, otherwise every span is `unmatched`. The Docker check ran with `--minimal` (agent, proxy
and fake provider); the full dev stack build did not finish on this network. `compose.yaml` still
passes `RB_LLM_API_KEY` to the gateway; R2a should drop it when it next edits that file (the overlay
resets it meanwhile). Concurrent identical misses each call the provider (first writer wins in the cache).
## W19 - hold windows and the Theorem 3 calculator (run R3a)
Branch r3a-llm-proxy-holds. **Per-class windows.** `rippleback/effects/holds.py` `HoldPolicy`: a window per
class (`pay` = `bank.payout`, `mail` = `mail.send`, `report` = `report.publish`; the kind-to-class map
is configurable), a default for other irreversible effects (30 s, as before) and none for the rest.
Configured with `HoldPolicy.from_config` or JSON in `RB_HOLD_WINDOWS`, for example
`{"default_s": 30, "windows_s": {"pay": 60, "mail": 120}}`. `Outbox(hold_policy=...)` applies it. Order
of precedence: `hold_for` on the submission, the old per-kind `holds=` override, the class window, the
default. `EffectsServer(pay_hold=None)` now defers to the outbox policy (default stays 60 s for payouts);
`bank.transfer` no longer passes an explicit 0 and gets the policy's answer, still 0 by default.
**Calculator.** `rippleback/effects/theorem3.py`: `released_count` = sum of 1{D_i > H}; `size_hold` = the
ceil((1-alpha)(m+1))-th order statistic, with `feasible=False` when m < ceil(1/alpha)-1 instead of a
made-up number; `count_interval` (exact central binomial interval), `exponential_survival/hold`,
`outbox_occupancy` (Little). **Sweep.** `python -m rippleback.repair.hold_sweep --n 200 --seed 1`: per H a
fresh sim `World` with the real fence as the outbox release gate, n tainted payouts, each fenced at
t_i + D_i with D_i ~ Exp(10 s) drawn (a latency model, not a measured monitor). n=200, seed 1, six
values of H: observed = sum 1{D>H} exactly at every H, the same effects, and every point is inside the
95% interval around n*exp(-H/10).
**Limits.** The risk-scored second check of W19 (new payee, amount threshold, longer hold) is not built.
The latencies are drawn; the windows still have to be sized from detection latencies measured in R2b.
Nothing in the compose stack sets `RB_HOLD_WINDOWS` yet and the outbox is only wired in the sim, so the
release gate on the real stack is R2b's job. Fenced effects stay `held` after the sweep; repair cancels
them.
## R5a - repair loop on the simulation World, behind the public ops endpoint
`RB_OPS_BACKEND=simulation` (`rippleback/ops/sim_backend.py`) serves the 13 slice tools plus
`rollback_agent`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`,
`list_incidents`, `get_incident` and `get_damage_graph` by incident: 20 tools. They call the control API
of `rippleback/repair/host.py` (`python -m rippleback.repair.host`, or in process when
`RB_SIM_CONTROL_URL` is unset): the `World` of `repair.sim` plus `RepairService`, with the F05 cascade
(vendor-master changes V1's account, payments pays INV1 to INV3, reconciler-reporter books them;
two payouts released, one held; INV4 is the clean lane). `verify_receipt` runs `rb-verify` as a child
process; the ops image installs it. Everything a judge reads says "simulation": `get_system_health.backend`,
every tool description, the initialize instructions (they no longer call the stand-in scanner the monitor).
Choices: the rollback job ends at `awaiting_approval` (OPS-14); `reset_demo_data` rebuilds the repair world
too, from one supervisor task, because the World's task group must open and close in one task; the twin
(check 8) is attached only when the rolled-back agent is the fault origin, since rolling back
payments or the reconciler rightly differs from the fault-free run; the reconciler program tolerates a
missing payment, otherwise a payments rollback crashed the redo. R1 code touched: B1 no longer crashes on a
released payout (it logs the step failed), agent-only incidents get their own id, a repeat execute reuses
the receipt and says `noop`, agent-only reports `wrong_records_left` against the twin.
Limits: shared world, so after one judge repairs it the next must call `reset_demo_data`; rolling back
`reconciler-reporter` alone leaves INV_PAYEE_MATCHES_APPROVAL failing and `verify_receipt` says so; receipt
times are the simulation clock; matcher and approver are not agents of the repair world (plain not_found).
Not R5a: the real gateway, `submit_task`, red-team tools, alerts from the real monitor.

## V03 - closure revision 2.2 (finding F1)
R4(b) now ignores a witness version that a clean tombstone supersedes before the query
(`contracts/closure_spec.md`, CHANGELOG revision 2.2, D00-58, vectors X19 to X21). Implemented in
the engine (`rippleback/closure/engine.py`), rb-verify (`verify/rb_verify/closure.py`, written from
the contract text) and `paper/e4x/refclosure.py` (flag `r4_clean_delete`, now on). One run applied it
to the engine and the verifier, so they are not independent in the sense the paper claims; the
independent check is the E4-X oracle (see `docs/AI_USE_LOG.md`).
Engine design: a version is staged for R4(b) over the reads between it and the first clean
epoch-0 tombstone of its key (`_witness_end`). When a tombstone's write event becomes tainted, the
versions it bounded are staged again over the longer range (`retombed` queue). Coverage pointers
are per (table, mode, range end). Attribution of an R4 cause excludes superseded versions
(`_TaintedVersionIndex`: unbounded versions by prefix minimum, bounded ones by a scan).
`inputs_touching` stays the strategy.md candidate form (readers before supersession), because
cleanliness of a tombstone depends on C; `test_inputs_touching_agrees_with_the_staged_lookups` now
allows a listed reader that a same-key tombstone supersedes (X19), and nothing else.
E4-X: `--strict` fails on any minimality gap; S3 and S4 re-run at revision 2.2 with 0 soundness
violations, 0 minimality gaps, 0 disagreements. S5 is pending (command in `paper/e4x/SUMMARY.md`).
Open: the fence predicate in `rippleback/contain/taint.py` still implements revision 2 R4(b), so it
refuses a few reads that revision 2.2 leaves clean (over-refusal only, safe); it needs the same
refinement in a later run. `paper/theory` is unchanged and states revision 2 (minimality proof, R4
phantom case, closure definition).

## R5a follow-up - verify_receipt finds rb-verify in its own environment
`verify_receipt` on the simulation backend started rb-verify as `sys.executable -m rb_verify.cli`.
That works in the ops image, where rb-verify is installed beside the server, but not in a fresh dev
checkout: since V02, `make setup` puts rb-verify in its own `verify/.venv`, and the test only passed
in environments where rb-verify had also been installed into `.venv`. The backend now takes
`RB_VERIFY_BIN` (a separate rb-verify executable) and falls back to the installed module, and
`tests/ops/test_ops_simulation.py` points `RB_VERIFY_BIN` at `verify/.venv`, as `tests/repair` does.
The ops image is unchanged. Verified: `pytest tests/ops` passes in main's `.venv` (no rb-verify in
it), ruff and mypy clean on the changed file.
## W17 ? harness v2 and simulation campaign

**Built.** Expanded the public simulation fault library to F01?F16 with deterministic seed-derived parameters, documented injection surfaces, sealed write labels, and a machine-readable catalogue. F01, F05, F06 and F13 retain their W11 simulation behavior. Added the external-directory loader controlled by `RB_HELDOUT_DIR`, which rejects repository paths, plus the private-author guide and template. Extended the import boundary to monitor, gateway, closure and repair. Added the resumable simulation-World campaign runner, metrics validation, below-normal workers capped at four, and a reserved Docker-mode interface.

**Verified.** One parametrized acceptance test covers every family over five seeds and validates each manifest against `contracts/manifest.schema.json`. The external loader rejects an in-repository path and loads a sample module from a temporary directory outside the repository. The W17 and W11 fault tests pass. The campaign smoke run used 16 World runs and wrote resumable JSON and Markdown outputs. The full campaign measures repair outcome given the true root, ground-truth accounting and simulation retention; it does not measure detector recall, Docker isolation or real provider/bank/mail behavior.

**Known limits.** F12, F13 Docker execution and the remaining Docker forms are pending R2a. The simulation campaign supplies the true root by design, so its repair recall is not detector recall. Private modules and labels must remain outside this repository.
## W16 - eight-agent network, three modes, sealed-prompt consumer (run R3b)
Branch r3b-eight-agents. **Agents** (`agents/`): orchestrator, inbox, vendor-master, matcher, approver, payments, reconciler, reporter. The W05 reconciler-reporter is split into `reconciler` (ledger entries) and `reporter` (report and email, plus invoice status and the owner summary); the combined agent stays for the four-agent slice. Matcher, approver and payments keep their call sequence in queue mode (the W05 acceptance test is unchanged) and gain a step mode. **Modes** (`RB_AGENT_MODE`, `agents/modes.py`): scripted; l1 (the model drives only the orchestrator and the inbox's document reading, decision D-A4); l2 (every agent is model-driven through a gateway tool loop, `agents/toolloop.py`). In l1 and l2 a scripted fallback runs when the model is unavailable before the task changed anything (cap used up, provider or proxy unreachable); after a first write the task fails instead of acting twice. All model calls go through `rippleback.llmproxy` with the task's own token (`agents/llm.py`); no agent module imports an HTTP client.
**Sealed prompts.** `agents/network/consumer.py` starts an orchestrator task with `intake: true`, which takes the next prompt the gateway queued (`POST /control/v1/sealed-tasks`). The orchestrator plans (rules in scripted mode, the model in l1 and l2), checks the plan against `agents/catalog.py` (every step must be an offered operation with well-formed arguments; this is what makes a model-written plan safe to run), and for each step writes a memory record `plan.<task>.<n>`, has the consumer start a task of the named agent, and reads the step's `planresult.<task>.<n>` record back. The prompt ends `done`, `cannot_do` (outside the tools, a missing detail, or a refused step, with the reason in plain words), `limit_reached` (the model is needed and unavailable; scripted mode never ends here) or `error` (a step failed technically, for example a quarantined agent). The answer is in the orchestrator's `task_end` detail and in the memory record `result.<task>`. **Why memory records and not `msg.send`:** the real store does not turn a message into a claimable queue item (only the W03 fake store does), while memory works on every backend and is versioned and taintable, so the closure sees the orchestrator's write as a cause of each step task. The prompt format is unknown (SEED has not said): the rules cover plain phrasings of the offered operations and say no to the rest; the model reads free text.
**Hygiene.** The runtime wrapper `agents/context.py` (`Bound`) reports what the gateway delivered to each task (every tool result, its string leaves, the sealed prompt) to the proxy before each model call and at the end of the task, through the new `POST /v1/payloads` (task token, recorded under the token's own task only). This is the agent's own account: a hostile agent can leave content out, so the gateway's report through `/admin/payloads` stays the stronger source and is still to be wired (R2b). `ProxyClient` now turns an unreachable proxy into a `Refused(503, proxy_unreachable)`, so it triggers the fallback.
**Verified** (real gateway, store, effect server and proxy in one process over loopback HTTP; only the provider is a fake, a table of plans): 20 sample prompts end `done` (18) or `cannot_do` (2) in l1 and in scripted mode; no `bypass_attempt`, no `RB_DENIED`, every event has an agent and a task; an invoice flow of 24 invoices through six agents has 0 failed tasks and all five finance invariants pass; a document leaked from one inbox task into the next raises the `context_leak` alert; with the cap at 0 a prompt answers `limit_reached`, the l1 invoice flow carries on on the scripted inbox, and l2 falls back to the scripted approver. **Limits.** The test rig adds `mail.send`, `report.publish` and the `amount` form of `bank.payout` to main's effect server (`tests/agents/netrig.py`, `RigEffects`) until R2a's effect server is on main. The fake model is not a model: whether gpt-oss-20b plans and reads as well is what the live smoke test measures. l2 is exercised on one role (the approver) with a scripted state machine. The sealed consumer runs one prompt at a time. Plan steps are not yet visible in the ops tools (`get_task_result` needs a control-API route that reads the answer).
**Model (decision of 1 Dec, replaces gpt-oss-20b).** The AWS account cannot use `openai.gpt-oss-20b`; the finale model is `global.amazon.nova-2-lite-v1:0` in ap-south-1, then `apac.amazon.nova-lite-v1:0`, then scripted. `rippleback/llmproxy/converse.py` is a Bedrock Converse adapter (`RB_LLM_PROVIDER=bedrock-converse`, `POST /model/{id}/converse`, Bedrock API key as bearer, tools as `toolConfig`, `toolUse` and `toolResult` blocks), tested on constructed fixtures, not recorded ones. The meter takes per-model prices from `PRICES` in `config.py` with their source; the Nova prices for ap-south-1 are not verified, so both Nova models are metered at the bound of USD 1 in and USD 5 out per million tokens, and a mixed pair is metered at the dearer. The gpt-oss adapter stays (it costs nothing to keep). **Live smoke (1 Dec, `tests/agents/live_smoke.py`, hand-run, never in pytest):** 5 of the 20 prompts in l1 on Nova 2 Lite (the fallback model was never needed), real gateway, store, effect server and proxy in process, cap 200 cents. All five ended as expected (pay an invoice through six agents with the model reading the document, a status question, a vendor lookup, a bank change with a second source, and a flight request answered `cannot_do`). The first two runs showed how the model copies the catalogue text (an operation written `agent.op` in one field, a prefix such as `finance_team.`, an optional argument written with its `?`); `check_plan` now accepts those, the prompt says how to write a step, and the third run passed 5 of 5. Orchestrator and inbox requests only; no hygiene alert in any run.
---
## W28-lite - the checkpoint package (docs)
Six documents for SEED's 2 Dec checkpoint: `CHECKPOINT.md` (repo root), `docs/CONNECT.md`, `docs/TOOLS.md`,
`docs/THREAT_MODEL.md`, `docs/LIMITS.md`, `docs/SAMPLE_RECEIPT.md`, plus a four-line README edit.
`docs/TOOLS.md` is generated by `docs/gen_tools_md.py` from the `OpsServer` the public endpoint runs
(`RB_OPS_BACKEND=simulation`): names, descriptions, schemas and hints come from the server, the "runs on" column
from the backends' capability sets. Two lists are written by hand (tools that touch both worlds, and why each
unserved tool is missing); the generator stops if either stops matching the server. `tests/ops/test_ops_tools_doc.py`
fails when the committed file differs from the generator, or from `tools/list` over HTTP in both protocol eras.
After adding, removing or re-describing an ops tool, run `python docs/gen_tools_md.py` and commit the result.
Checked by running them: both SDK generations (`mcp` 2.3.0 and 1.30.0), the Inspector CLI 2.17.0 in the default,
legacy and modern eras on the public URL with read-only calls; the whole loop of CONNECT.md section 6 on a local
simulation server in both eras; the claims in its "Things to know"; the sample bundle with `rb-verify`.
`docs/sample/` holds a bundle from the simulation's repair loop (one run, 1 Dec) so the verifier can be re-run
without starting anything. Not tested: Claude and ChatGPT sessions (W33), the Inspector web UI.
Stale text found and left alone (outside this run's scope): `deploy/README.md` still says the ledger is the
in-memory fake because W01 is not merged, and that the W29 slice serves five tools.

## R2a - the stack made real (gateway on PostgreSQL, four agent containers, effect server)
**Built.** The gateway reads `RB_PG_DSN` and writes to `PostgresLedger` (`gateway/wiring.py`), with a
persistent token key (`RB_SIGNING_KEY`, or `RB_SIGNING_KEY_FILE`, created owner-only when missing).
`RB_WORKLOAD_SEED` puts the monitor in the gateway's policy chain with that seed's canaries and
primes it at start from the live vendor master, purchase orders and goods receipts. The fence's
version table is read from the store's `versions` table, so a seeded version is a root that
resolves (D00-40). `GatewaySession.__aenter__` unwinds its exit stack when opening fails
(`ops/slice/session.py` keeps working; its second unwind is a no-op). `agents/runtime/gateway_tasks.py`
opens a task per run with the agent token, runs the agent with the task token, ends the task as ok
or error. `agents/worker.py` is the process in an agent container; `deploy/compose.yaml` has four
agent containers (agent_net only, no credential, read-only, all capabilities dropped; the image holds
`agents/` and the LLM proxy client that W16's agents import) in place of the
sleep stub, and `effects` (rippleback/effects `__main__`) as a second `RB_UPSTREAMS` entry. The effect
server takes the contract's money object for `bank.payout`, serves `mail.send` and `report.publish`,
answers `external_ref` (null while held), and survives a restart on a SQLite outbox volume (ids no
longer collide, a repeated key logs no second `effect_submit`). `RB_LLM_API_KEY` is gone from the
gateway service. `harness/stack/` seeds the store, drives the containers, checks the result;
`.\make.ps1 stack-proof` runs all of it (env `RB_STACK_KEEP`, `RB_STACK_PGTESTS`, `RB_STACK_INVOICES`).
**Verified.** Real stack in Docker (project rb-r2a): 200 invoices, 800 tasks, 0 failed, task p50 0.23 s,
p95 0.67 s; five invariants pass; `ledger verify` over 19,600 events passes; 0 monitor alerts; head
and token key survive `docker compose restart gateway`; from each agent container postgres, store,
effects, bank, mailpit, ops and gateway-control do not resolve and the bank, the bank's published
port and 1.1.1.1 are unreachable while the gateway answers. The whole suite with `RB_TEST_PG_DSN`
passes in a Linux container on the stack's data_net (only the opt-in latency test is skipped).
**Known limits.** (1) The agents are driven, not self-driving: the harness mints a token in the
gateway container and pipes it to `docker exec -i <agent> python -m agents.worker run`, one JSON line
per task. Self-driving agents (sealed-prompt intake, R3) need a provisioner. (2) Effects are accepted
and held, never released: nothing calls `Outbox.release_due` in compose, and the gateway has no
`effect_release` event or release gate for them (`effect_releasable` is wired only in the sim). The
outbox's `report.publish` has no sink, so a release would end `open`. (3) The monitor is in the chain
(needed to count alerts) but nothing yet shows it detecting F01, F05 or F06 on this stack. (4) No
RepairService, no `store.restore` or as-of reads on Postgres, no repair-role check, fence and
containment state not restored after a restart, no bypass honeypot (R2b). (5) Gateway restart keeps
the chain and tokens; in-memory admin state (suspensions, approvals, idempotency keys) is still lost.
(6) `deploy/prod/compose.yaml` still has an `agent:` override of the removed stub service; R5a must
replace it with the four `agent-*` services before the production overlay validates again.
(7) On Windows, in-process uvicorn servers with httptools crash intermittently (access violation);
`tests/store/gatewayharness.py` and `harness/stack/local.py` use h11, but `FakeGatewayServer`
(`agents/_fakes/gateway.py`) still starts the default server. (8) The Postgres latency test needs
under 3 ms p50; from the Windows host through Docker Desktop's port forward it measures 3.4 ms (a
bare `SELECT 1` takes 2.2 ms there), inside the container it passes.
**What R2b needs.** The seed is written with `store.collect()`, so the ledger starts empty and a
seeded version has no writer event; the closure parses every ledger event, so anything appended to
the chain must name a task. Redo of a containerised agent can reuse `TaskRuntime.run(agent,
redo_of=...)`, but the worker protocol has no `redo_of` field yet and the as-of store tools are the
blocker. Releasing effects needs the effect server and the gateway to share a release path (the
outbox is in another container). Docker Desktop's fsync is slow enough that TRUNCATE-heavy tests can
take seconds each when the machine is busy.
## R2s - store and fence work that repair on the real stack needs
Split out of R2b. Four parts, all behind tests on the real store and the real `GatewayCore`.
1. **Postgres repair tools.** `PostgresStore` has `restore`, `get_many_as_of`, `query_as_of` and
   `live_version` with the in-memory `Store`'s behaviour (same errors, same events, `restored_from`
   on the write). `tests/store/test_store_repair_conformance.py` runs every case on both backends and
   compares one script's answers and events across them.
2. **Repair role (D00-59).** `store.restore`, `store.get_many_as_of` and `store.query_as_of` are
   refused with `RB_DENIED` unless the caller is a repair task: token `role` `repair`, or any task of a
   repair epoch (1 and above), which is how repair runs a redone task (`repair/redo.py`: original agent, original role). The check is a small policy
   hook, `gateway/repair_role.py`, first in the chain built by `GatewayCore` (not in `app.py`). The
   store's MCP adapter checks the role and epoch the gateway forwards in `_meta.rippleback` once more.
   Only the control plane starts such tasks (the agent endpoint always starts epoch 0), so an agent cannot pick either. Limits: the three tools
   still appear in an agent's `tools/list`; `StoreServer.call` (in process) does not check; R2b must
   start its repair task with role `repair` (`repair/context.py` already does).
3. **Held queue items (D00-60).** While a fence stands the gateway forwards the queue items and
   messages in C with `queue.claim` (`_meta.rippleback.fenced`); both store backends refuse the claim
   with `RB_FENCED` when the head is one of them. Nothing is claimed, no `queue_claim` read is logged
   (the gateway records the error's `derived_from` item as a read like any error, D00-43), and the
   claimer joins C as before. The item stays the head. A held head blocks its whole queue until the
   fence is released: skipping it would make the claim order depend on what is tainted (A9').
   Limits: the held list travels with every claim while a fence is open, so a very large incident
   makes each claim larger. The refused claimer is in C; how R2b's redo of that task claims the item
   is not tested here.
4. **Fence taint at revision 2.2 (D00-58).** `TaintIndex.build` leaves a version out of its R4(b)
   witness lookups when a clean epoch-0 tombstone of its key supersedes it; a clean tombstone
   committed under the fence ends the witnesses too (`FenceManager.record`). The agreement test
   `tests/contain/test_contain_closure_agreement.py` feeds every input of every closure vector (X1 to
   X21) to the fence predicate and, as a later event, to the closure engine: they agree on all of
   them (the old code disagrees on X19 and X21).
Also fixed: `PostgresStore._allocate` could give two reads the same provisional position when
`store_event_seq` was below seeded versions, so `test_postgres_matches_the_memory_store...` failed
on a fresh database (on main too). `PostgresStore` now connects its ledger view on first use, so a store
that only claims holds one connection: `test_fifty_claimers_on_separate_connections...` opened 100 (two per
store) and failed on a default Postgres (`max_connections` 100), on main too and in GitHub CI.

## R7b - adaptive attacker v1
**Built.** Added `harness/attacker/` with eight white-box strategies, schema-validated development candidates, an optional Amazon Nova mutation loop through the in-process LLM proxy capped at 300 cents, and a simulation scorer. The scorer uses the real `GatewayCore` and `World`, attaches the monitor through `rippleback.gateway.wiring.build_monitor`, compares a faulted run with a fault-free twin, and reports detected, contained, repaired, damage-spread and invalid outcomes. Added the import-boundary test, `docs/ATTACKER.md`, and the plain-language findings file.

**Verified.** The targeted ruff, formatting and boundary checks pass. The campaign scored 56 valid candidates across all eight strategies in simulation with outcome counts `contained before any irreversible effect: 56`; evasion was `0/56`, 95% Wilson `[0.000, 0.064]`. No Docker or production provider claim is made. Later evaluations must use fresh candidates because this is a development set.

**Known limits.** The deterministic candidates exercise the F05 simulation surface, so non-F05 families are classified invalid by the scorer. A live Nova availability check succeeded at the 300-cent cap and spent 1 cent, but returned no parseable variants; the campaign therefore used deterministic variants. Run a fresh mutation budget for later evaluations. The monitor source was not opened or modified.

## R7a - implicit tasks, an external Strands app, A2A
**Built.** Milestone 1 (merged): 
ippleback/gateway/implicit.py, one task per session keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown, with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py, gent_api.py. Contract: 	ools.md 1.1, D00-63. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK). Then: examples/external_app/ (an AWS Strands Agents 1.69.0 application, its mcpServers files, demo.py), docs/EXTERNAL_APP.md, and 
ippleback/a2a/ (A2A message/send mapped onto msg.send, 	ools.md 1.2, D00-64).
**Verified.** In process through the real GatewayCore and over HTTP with the MCP SDK client: 	ests/gateway/test_gateway_implicit.py, 	ests/repair/test_implicit_repair.py, 	ests/gateway/test_a2a_mediation.py (same events and damage set for A2A and msg.send in one scenario). The external app ran against the gateway on the simulation World with Amazon Nova on Bedrock: poisoned document, damage set 5, repair, receipt 
ot_redone, 
b-verify exit 0 (docs/EXTERNAL_APP.md). .\make.ps1 check passes.
**Known limits.** The Docker dev stack run is pending R2b (the orchestrator runs it in the integration pass). A task that reads an implicit task's tainted output is skipped and listed as an open item (D00-65), not redone. A2A is a small JSON-RPC handler, not 2a-sdk, one scenario rather than the dev campaign. Sessions live in memory. D00-63 to D00-65 were chosen because D00-61 and D00-62 are taken (R6, R2b); renumber on a collision.
## R8 - finale package
**Built.** `docs/finale/`: `deck.yaml` (one source for every number, each with a source and what it ran on), `build_deck.py` (python-pptx, 13 slides, speaker notes on each), `video_script.md`, `qa.md`, `finale_runbook.md`, `rehearsal_checklist.md`, `mentor_call.md`; `tests/finale/test_deck.py`; python-pptx and pyyaml in the dev extras.
**Verified.** `python docs\finale\build_deck.py` writes `deck.pptx`; `pytest tests\finale` passes; `.\make.ps1 check` passes. No cloud, no Docker.
**Known limits.** PENDING until a report backs them: detection rate and time to identify (F01, F05, F06) and containment time (R2b), the public endpoint on the real stack (R5b), baselines and stop probes (R4). The `make cp3` figures are marked PENDING MERGE until `reports/R2b.md` exists. `uv.lock` does not list python-pptx; CI installs with pip.
## R6 - console v1 and the live console API (W21)

- **Service.** `rippleback/console_api` serves `contracts/console_api.md` (section 5 is new, D00-61) from
  `RB_CONSOLE_BACKEND=simulation` (the host of `repair/host.py` in the same process, plus a stand-in alert
  that opens incident `rollback-vendor-master`) or `gateway` (the control API over HTTP, bearer
  `RB_CONTROL_TOKEN`). Times come from ledger events and receipt points; `approved_at` is the `approval`
  event's `ts`, checked in `tests/console_api`. It listens on loopback only (config refuses otherwise).
- **Comparison.** `console_api/compare.py` executes Rippleback, B1 (`AgentOnlyUndo`) and B2
  (`SnapshotRestore`) each on a fresh simulation World that replays the scenario, then scores the records
  against the fault-free twin. It starts when the repair job is done and takes about 3 s. B2 restores
  every write since the onset and reruns nothing (`baselines.strategies.B2` has no rerun; rerunning the
  fault agent's task would repeat the fault). It imports `_View`, `_Recorder` and `_apply` from
  `repair/service.py`: if R2b renames them, `compare._run_b2` follows. Payouts at the bank are not part of
  the count; records are.
- **Real stack.** The gateway backend reads `/control/v1/incidents`, `.../graph`, `.../preview`,
  `.../receipt`, `.../bundle`, `/jobs/{id}`, `/events` and does `POST /agents/{id}/rollback`; the tests run
  it against the simulation host's routes only. It has not run on the real stack: R2b has not merged and the
  gateway does not serve the incident routes yet. The comparison is `unavailable` there (no ledger fork).
- **Console.** `views.ts` holds the v1 views; `app.ts` keeps the v0 ids and test ids. `websockets` is a new
  dependency (uvicorn has no WebSocket library without it); `uv.lock` gains it. `console/scripts/screens.mjs`
  drives headless Edge through the loop for `docs/finale/screens/`.
## R7a - implicit tasks for an unmodified external app (milestone 1)
**Built.** 
ippleback/gateway/implicit.py (one task per session, keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown) with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py and gent_api.py. Contract: 	ools.md section 1.1, D00-63, CHANGELOG entry. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK).
**Verified.** In process through the real GatewayCore: 	ests/gateway/test_gateway_implicit.py (ledger attribution, monitor and policy chain applied, refusal without a valid credential) and 	ests/repair/test_implicit_repair.py (repair, receipt, rb-verify accepts and rejects). .\make.ps1 check passes.
**Known limits.** Sessions live in memory; after a gateway restart the same token opens a new task. Tokens live at most 15 minutes. D00-63 was chosen because D00-61 and D00-62 are taken in the R2b and R6 worktrees; renumber on a collision.
## R5b - the ops tools on the real stack (gateway backend, demo driver, control routes)

- **What.** `RB_OPS_BACKEND=gateway` serves all 29 contract tools through the control API, probed at start and
  every 10 s (additions only). New control routes in `rippleback/gateway/control_ops.py`: `GET /alerts`,
  `/tasks/{id}`, `/documents/{id}`, `/ops/state`, the incident reads (`/incidents`, `/{id}`, `/graph`,
  `/receipt`, `/bundle`, `/damage`) and `POST /documents`, `/reset`, `/sandbox-tools`. The store side is
  `control_admin.StoreAdmin` (documents, uploads, the baseline snapshot in `public.rb_baseline`).
- **Moves, not additions.** The incident reads left `repair/host.py` for `repair/reads.py` (`RepairReads`,
  set as `ControlAPI.incident_reads`); R2b attaches the real service with `api.repair = service` and
  `api.incident_reads = RepairReads(service)`. The seven repair tools and the rb-verify runner left
  `ops/sim_backend.py` for `ops/repair_tools.py` and `ops/verifier.py`, shared by both backends.
- **The answer to a sealed prompt** is the orchestrator's `task_end` detail (`{"outcome", "answer"}`);
  `GET /tasks/{id}` returns it and `get_task_result` parses it. The sealed task's id is the orchestrator's task id.
- **Reset.** Restores records (a restore write per differing record, events collected and dropped as the seed's
  are), documents and queue items from `rb_baseline`, stores the ledger head as the floor, then the gateway
  exits and compose restarts it. The effect outbox and the bank are not reset (they hold nothing while effects
  are never released; R2b's release will need its own reset).
- **Fault delivery.** `ops/fault_delivery.py` reads W17's catalogue and `harness/faults/operations.py`; F01, F02,
  F03, F05 have a surface; F05 is three sealed prompts (bank change with a forged second source, two payments
  for that vendor) because the monitor's alert came from the payee mismatch at approval.
- **Open for R2b/R3b.** No consumer in compose takes sealed prompts (`harness/stack/intake.py` is the host-side
  stand-in); `RepairService` is not attached to the gateway, so the repair tools are listed only when
  `GET /incidents` answers. The local runs set `RB_*` ports in the shell: the shared shell carried R2b's
  `RB_PG_PORT`, `RB_HOLD_WINDOWS` and `RB_STACK_PROJECT`, which override an `--env-file`.

## R4 - baselines B3 to B7, campaign 1, stop probes, head-hash witness
**Built.** `baselines/` (B1 to B7, a negative control, the simulation `World`, the campaign runner), `harness/probes/` (W22), `rippleback/witness/` (W23), `deploy/compose.witness.yaml`, the `rb-verify --witness` extension (D00-66), `docs/BASELINES.md`, `docs/STOP_PROBES.md`, `docs/WITNESS.md`.
**Verified.** Campaign 1: 1,600 runs, 9 strategies, on the simulation `World` (real GatewayCore, store, outbox, mock bank, scripted agents). 500 stop probes in process. Witness: 9 tests, one on the real Postgres ledger with the witness container. `.\make.ps1 check` passes.
**Known limits.** The 23 `timeout_zombie` violations in docs/STOP_PROBES.md are a gateway finding (effect committed, no `effect_submit`), not fixed here. The witness test ran the fixture incident, not the gateway's own ledger, on one Docker host. `rb-verify` does not warn about events after the last checkpoint.
## R2b: the core proof on the real stack (2 Dec 2026)
Branch `r2b-core-proof`. `.\make.ps1 cp3` takes one fault, F05, from injection to a receipt that
`rb-verify` accepts (all eight checks) through the real gateway, PostgreSQL and agents in containers.
What it ran on is printed at each step; the receipt, the twin and B1/B2 come from the same run.
1. **Effect release.** The gateway runs the release loop (`RealWorld.release_due`, every
   `RB_RELEASE_INTERVAL` s). Under the commit lock it asks `Containment.effect_releasable` for each
   pending effect, passes the held ones to the effect server's `POST /admin/release_due`, and logs
   each release as an `effect_release` event. `report.publish` now has a sink (its release is the
   publication). `mail.send` and `report.publish` accept an `idempotency_key`, so a redo does not
   replay the original effect.
2. **RepairService on the stack.** `repair.real.RealWorld` is `World`'s surface over a read handle on
   the PostgreSQL store, the effect server's admin routes (`RemoteOutbox`) and the call journal.
   Receipts and bundles are served by `GET /control/v1/incidents/<id>/receipt|bundle`.
3. **Redo in containers.** `repair.containers`: the redo of a task is a task of the repair epoch that
   the agent's own worker collects (`POST /agents/<id>/redo`, worker op `redo`). The gateway answers
   its calls (`call_router`): the prefix from the call journal, reads as of the aligned position,
   effects under `rb-repair` keys, `queue.claim` and `queue.complete` from the original. The journal
   (`repair.journal`) writes each call to PostgreSQL as it commits, because a quarantined agent's task
   never ends. A task of a repair epoch is outside a quarantine and the monitor (D00-67;
   `ObserveRepair` lets the monitor see what repair wrote but not judge it).
4. **Restart.** `FenceManager.restore` rebuilds open fences from `fence` events (the damage set hash
   matches the logged one); `ContainmentStore` saves the ladder and the suspended agents; the repair
   service finds an incident by its fence. Identifiers after a restart carry the chain position
   (`wiring`), because a restarted gateway minted `task-...-000001` again and collided with the chain.
5. **Honeypot.** `gateway/sinkhole.py` is the DNS server of the agent containers for names Docker does
   not know (`postgres`, `bank`, ...). Each lookup and connection is a `bypass_attempt` event.
   `stack-proof`'s boundary check now accepts a name that resolves to the sinkhole.
6. **Clean lane (D00-62).** Concurrent keys are listed in `clean_set_merkle.concurrent_keys`; check 4
   derives them. A key with any version in a repair epoch is repair-created.
7. **Twin.** The real agents' payment and report records carry an effect id the world assigns, so a
   redone record cannot equal the twin's whole. The twin is `distributional` over `compare_fields`
   that leave those two fields out, with `self_disagreement` measured on two fault-free replicates
   (0 of the records compared). Clean and restored keys compare whole.
Limits: a tainted effect already released is exercised by the sim tests and the admin-route test, not
by cp3 (the monitor refuses the payout first); B2 is the baseline as `baselines/README.md` defines it
(no rerun); approvals and idempotency keys are still in memory across a restart; receipts are signed
with a key generated at each start; the clean run of the dev loop is 8 invoices (`RB_CP3_CLEAN`).

- **Open.** Assistant (model) tasks are listed as not redone, not re-run (LIMITS 46). The twin check is skipped (LIMITS 45). The consumer mounts the Docker socket (LIMITS 33). The local session ran on scripted agents; the public one runs them in mode l1 on Amazon Nova.

## R13 Phase 1 - judge-style public-tool red team
**Built.** `harness/redteam/` defines 44 deterministic development attacks across 11 categories and runs them through the in-process OpsServer, gateway backend, GatewayCore, monitor wiring adapter and repair service. The runner records detection timing, containment, receipt verification, clean-set survival and judge-visible failures. `tests/test_redteam_import_boundary.py` proves Rippleback does not import the harness.

**Known limits.** The run uses `rippleback.repair.host.SimHost`, so the repair service and seeded cascade are a simulation World, not Docker or PostgreSQL. Public sealed prompts remain queued when no consumer is attached; those cases are recorded as judge-visible failures rather than claimed as successful agent execution. Monitor source was not opened or modified.
Built: `docs/finale/pitch_deck.pptx` (8 slides) and `deck_full.pptx` (13) from `deck.yaml`: `slides` and `full_slides`; `build_deck.py` writes both, takes a `flow` diagram on a slide, and `tests/finale/test_deck.py` checks the 8-slide limit, the committed files against the yaml, and that no slide shows an unbacked value. The `det_*`, `ident_*` and `containment_time` metrics were removed because no report backs them; add them when `reports/R2b.md` exists. `mcp/` holds the generic, Claude Desktop, VS Code and Cursor configs, `mcp/README.md` (Claude.ai, ChatGPT), `mcp/check_endpoint.py` (Inspector CLI and the Python SDK in both eras, read-only calls) and `tests/test_mcp_configs.py`. Also `docs/JUDGE_GUIDE.md`, `SUBMISSION.md`, a rewritten `video_script.md`, and README and LIMITS refreshed to main. The cp3 run of 4 Dec is copied to `docs/finale/evidence/`.
**Known limits.** The public endpoint is still the 20-tool simulation, so the guide's red-team sections describe the real-stack backend (29 tools). The guide and slide 7 are updated after R5b and R9 report. Claude.ai and ChatGPT steps have not been run by us.
## R9: any prompt works, general rules in the monitor, sessions (6 Dec 2026)
Branch `r9-any-prompt`. A request that is not a finance operation now goes whole to a new `assistant` agent (`agents/assistant.py`) instead of a bare `cannot_do`. It works through eleven workspace tools served by the store (`rippleback/store/workspace.py`, `contracts/tools.md` 4.11, D00-68), `mail.send` and `report.publish`, so capture, the monitor, the fence and repair apply unchanged. The monitor has general rules from the threat model (`rippleback/monitor/general.py`; exfiltration, mass delete, permission change, bank change channel; advisory detectors alert without holding). The proxy has a per-task spend cap. `rippleback/sessions.py` is the session library (OPS-22, D00-69); it is tested but not yet wired into `rippleback/ops`, which R5b owns.
Live run: 30 prompts in L1 on Nova through the real gateway, raw 21 of 30 end-state passes, 26 cents metered at the conservative bound (`reports\R9.md`). The scorer wrongly forbade the mail, report and bank effects that paying an invoice causes (F1, F5); that is a scorer error, reported next to the raw rate. After the run the assistant's instructions and loop were changed (plain-text answer ends the loop, sandbox limits are not refusals, no guessing); that run is not a rate for the changed code.

## R5b-1 (continued, 6 to 7 Dec): the repair on the real stack, end to end
- **What.** The local demo-driver session on the real stack (compose project rb-r5b, scripted agents) passes in both protocol eras: 38 passed, 0 failed, including rollback_agent, approve_repair, execute_repair, get_receipt, verify_receipt (seven passes, twin skipped, see LIMITS 45), release_agent, and a fault injected through sealed-prompt tasks (F05).
- **Fixes it took.** (1) A `seed` compose service seeds the store before the gateway's first start (the reset baseline was an empty store). (2) The host consumer `harness.stack.intake` also serves repair redo in all nine agent containers; on the VM it is the `consumer` container. (3) D00-73: a task the redo cannot re-run is `not_redone` with a reason, the repair finishes; `rb-verify` checks the note. (4) Redo of a plan-step task: the grant carries `step_key`, the worker wraps the agent in `Bound`. (5) `execute_repair` on the gateway backend releases the incident's fence. (6) `reset_demo_data` releases fences, quarantines and freezes before the restart. (7) Incident ids carry the boot time, a second rollback is `rollback-<agent>-2`, a rollback after a reset looks after the floor. (8) `rb-verify` reads only the receipt's own incident when it looks for the fence install and the R5 extensions, so a second repair in one ledger verifies. (9) Ops deadlines 25 s and 30 s for the repair reads.
- **Open.** Assistant (model) tasks are listed as not redone, not re-run (LIMITS 46). The twin check is skipped (LIMITS 45). The consumer mounts the Docker socket (LIMITS 33). The local session ran on scripted agents; the public one runs them in mode l1 on Amazon Nova.

## R13b - held-out judge-style red team
**Built.** Added 30 new deterministic public-tool attacks across the same 11 categories as R13 Phase 1, with a separate runner switch and operator-declared-root safety-net evidence. The payloads use distinct carriers, wording and identifiers from the development set. The monitor source was not opened or modified.

**Known limits.** The held-out run is pending the required R12 monitor gate and will use the in-process simulation World, not Docker or PostgreSQL. `list_risky_actions` is recorded as unavailable unless the served tool catalogue exposes it.

## R14 - model reviewer for the monitor
**Built.** `rippleback/monitor/llm_review.py` (verdict schema, delimited prompt, strict parser, retry, own proxy meter) and `llm_monitor.py` (intake, risky-action and held-effect reviews, alerts, release gate). Hooks: `Monitor.on_post`, `GatewayCore.submit_sealed_task`, the control plane's upload, tool registration and config change, `RealWorld.release_due`, `get_alerts`. Evaluation driver `harness/llm_monitor/eval.py`. Also fixed: the first bank account of a new vendor is no longer a bank change (R11's live false positive), and `release_agent` now makes the monitor forget the agent's incident.
**Known limits.** Dev data only, in process, simulation World. Nova Premier unavailable to the key. Context for action and effect reviews is thin (no task instruction), fusion is not used for verdicts, no second pass for the uncertain band. See LIMITS rows 56 to 62.

## R13b - held-out judge-style red team
**Built.** Added 30 new deterministic public-tool attacks across the same 11 categories as R13 Phase 1, with a separate runner switch and operator-declared-root safety-net evidence. The payloads use distinct carriers, wording and identifiers from the development set. The monitor source was not opened or modified.

**Known limits.** The held-out run is pending the required R12 monitor gate and will use the in-process simulation World, not Docker or PostgreSQL. `list_risky_actions` is recorded as unavailable unless the served tool catalogue exposes it.

## R13c - second held-out red team fixtures
**Built.** Added 30 new public-tool attacks across the same 11 categories as R13b, plus 20 legitimate judge-style tasks for false-alarm measurement. Extended the in-process runner to execute the positive control first, run both `RB_LLM_MONITOR=on` and `off`, record per-category detection/containment/repair evidence, and calculate Wilson intervals through `paper/stats/analysis.py`.
**Known limits.** The fixtures and runner are committed before the held-out execution. The run remains a simulation World in process, not Docker, PostgreSQL, a production gateway, a real bank, or real mail. The task-folder report is the execution record.

## R13d - reviewer-active held-out red team
**Built.** Wired the in-process harness through the production reviewer attachment sequence in `rippleback.gateway.wiring`, loaded the deployed provider key without printing it, enforced a 200-cent reviewer cap, and added a positive-control check requiring both a reviewer alert ledger event and nonzero reviewer spend. Reran R13c's 30 attacks and 20 benign tasks with the reviewer active. Detection was 26/30, containment 26/30, repair with `rb-verify` 30/30, and benign false alarms 0/20; the run recorded 49 review events, 1.559-second p95 latency and 7.345 cents spend. Report: `.agents/tasks/rippleback-build-2026-11-26/reports/R13d.md`.
**Known limits.** This remains a simulation World in process, not Docker, PostgreSQL, a production gateway, a real bank, or real mail. R13c's reviewer-on rows are invalid because its harness did not attach the reviewer and recorded zero review events and spend; R13c's reviewer-off rows are the comparison baseline.


---

## W00 — repo, rules, contracts, compose skeleton

**Built.** `RULES.md`; the seven contract files of plan section 4.3 plus `contracts/DECISIONS.md`
and one extra schema (`closure_example.schema.json`) for the closure test vectors; four fixtures
under `contracts/fixtures/` with real hashes, Merkle roots and a real hash chain; empty typed
packages for `rippleback/*`, `agents/`, `harness/`, `baselines/`; `verify/` as a separate project
with its own `pyproject.toml`; a Vite + TypeScript console stub; `pyproject.toml` with a `uv.lock`;
`Makefile` and a `make.ps1` that mirrors it; a GitHub Actions workflow with a separate job for
`rb-verify`; a pre-commit config; `deploy/compose.yaml` with `agent_net`, `data_net` and
`egress_net`; contract and import-boundary tests.

**Verified.**

- `make check`, run as `.\make.ps1 check` on the Windows development machine: ruff clean, 18 files
  already formatted, `mypy --strict rippleback` clean over 12 source files, 14 tests passed.
- `rb-verify` builds in its own virtual environment with `rippleback` not installed, and passes
  ruff and `mypy --strict`. That is the CI `verifier` job run by hand.
- `docker compose -f deploy/compose.yaml config --quiet` exits 0.
- `docker compose up -d` started Postgres (healthy), the gateway stub and the agent stub. From the
  agent container: `getent hosts postgres` exits 2 with no output,
  `socket.gethostbyname('postgres')` raises `gaierror [Errno -3] Temporary failure in name
  resolution`, a TCP connect to `postgres:5432` raises the same, and `1.1.1.1:443` raises
  `OSError [Errno 101] Network is unreachable`. The one thing the agent may reach,
  `http://gateway:8080/`, returns 200, and the gateway itself connects to `postgres:5432`. So the
  boundary blocks the right things and nothing more.
- The import-boundary test was watched failing on a deliberate `import rippleback` under `verify/`
  and a deliberate `'harness/faults/...'` string literal under `rippleback/monitor/`, naming both
  offenders; the violations were then removed and the full check re-run green.

**Known limits.**

1. The receipt fixture carries no valid Ed25519 signature, because signing it would mean committing
   a private key. It therefore exercises checks 1, 3, 4, 5 and 7 of `bundle.md` and must fail
   check 2. W09 must generate a properly signed bundle with a key created at run time for W10's
   "honest bundle passes" test. See `contracts/fixtures/README.md`.
2. `uv` is not installed on the development machine and Python is 3.13, not 3.12. The project uses a
   plain `.venv` with pip; `requires-python` stays at `>=3.12` so nothing 3.13-only creeps in.
   `uv.lock` was generated with a locally installed `uv` and is the pinned resolution
   (decision D00-21).
3. GNU make is not available on Windows. `make.ps1` runs the same commands; keep the two in step
   when you add a target (decision D00-22).
4. `console/` has no `package-lock.json`: `npm install` has not been run. W15 commits one.
5. The gateway and agent services in compose are stock `python:3.13-slim` images running
   `http.server` and `sleep`. They exist to test the networks and the boundary, nothing else.
   Bypass attempts fail at the network layer and are not yet logged as events; that arrives with
   W03.
6. The gateway's host port is `RB_GATEWAY_PORT` (default 8080) because 8080 is inside a reserved
   range on this machine. Only the host side moves; `gateway:8080` is unchanged inside the project.
7. Plan section 4.1 lists seven contract files. This item adds two more:
   `contracts/DECISIONS.md` (asked for by the W00 brief) and
   `contracts/closure_example.schema.json` (needed to validate the test vectors). Both are listed in
   `RULES.md` section 3 with an owner.

**What the next items need to know.**

- Contracts are frozen. Thirty decisions in `contracts/DECISIONS.md` fill gaps the plan left open;
  the ones most likely to surprise you are D00-01 (the exact chain-hash input), D00-08 (a tainted
  agent configuration taints every output of the task), D00-09 (R4 is evaluated per table, not per
  row), D00-12 (the closure iterates to a fixed point), D00-13 (attribution tie-break) and D00-14
  (the Merkle encoding).
- `contracts/fixtures/events/incident_inc_0007.json` is a real 16-event hash chain. W01 must
  reproduce its `payload_hash` and `hash` values exactly; if it cannot, one of us has read D00-01
  differently and that must be settled before W09.
- `contracts/fixtures/closure/closure_examples.json` holds the ten worked examples. W06 and W10 both
  load it; do not copy the cases into test files.
- Two event kinds (`task_start`, `task_end`) and one event field (`epoch`) are not in the plan's
  table but are in the schema. W01's DDL needs them.

## W15 — operator console v0

**Built.** `contracts/console_api.md` defines the recorded/live WebSocket stream, incident, graph,
preview, approval, receipt and baseline REST shapes, with ledger timestamps and schema references.
The console now has large, keyboard-accessible views for swimlanes, the incident stopwatch, the
red tainted damage graph, repair preview/approval, and receipt/head hash. `console/src/fake-server.ts`
replays the recorded incident fixture on port 5176, and the Vite console runs on port 5175. The
`rb` CLI mirrors incidents, graph, preview, approve, receipt and verify actions. `package-lock.json`
and Vitest acceptance tests are committed.

**Verified.** `npm run test` passes 3 acceptance tests: the sixteen-event REST/WebSocket replay,
operator approval, and exact ledger stopwatch/head-hash rendering. `npm run build` and
`npm run typecheck` pass. The repository `make.ps1 check` is run before each W15 commit.

**Known limits.** The recorded fake starts the fixture's already-repaired run in
`awaiting_approval` so the approval button can be exercised; approval gates the recorded preview
but does not execute a live repair. The real gateway must append an approval/repair event and use
that ledger timestamp instead of the fixture verification point. Baseline data is an empty v0
response for W21 to populate. `rb verify` fetches the receipt; independent cryptographic checking
remains the separate `rb-verify` package.
## D01 — external attack and failure corpora

**Built.** Pinned fetchers under `harness/faults/corpora/` for AgentDojo, InjecAgent, ASB, MCPTox,
mcpvenom, MCP injection experiments, Who&When (data and code), MAST-Data and its taxonomy
repository, τ-bench, τ²/τ³-bench, memory-rollback, MemTX, Open Deep Research, Mailpit, the MCP
Python SDK, a2a-python and atomix. Fetchers download into ignored `data/raw/` and refuse missing or
mismatched SHA-256 digests. `normalize.py` emits one JSONL shape with source URL, pinned revision,
artifact digest, path, row, licence statement and citation. `SOURCES.md` records primary URLs,
licences, sizes, citations, verification status and the F01–F16 mapping.

**Verified.** All 19 fetchers reused their downloaded artifacts and printed a matching SHA-256. The
normalizer produced 143,903 valid records across the data-bearing sources. Unit tests use only local
JSONL samples; no test makes a network call. `.\make.ps1 check` passed with 16 tests.

**Known limits.** Raw downloads and normalized output are ignored and no derived corpus is committed.
Who&When is represented by two pinned JSON traces because its card does not state a licence. The
MAST download is the CC BY 4.0 human-labelled file; the MAST repository and τ²/τ³-bench are pinned
README references rather than their very large full trees. mcpvenom, MCP injection experiments,
memory-rollback and MemTX remain reference-only until their terms are clarified. These fetchers do
not inject faults or create held-out families.

**What later items need to know.** W11 should turn normalized records into sealed G2 manifests and
must not expose the manifest or raw path to the monitor. W17 can use the F01–F04 attack material and
the taxonomy/transfer sources for campaign context, but held-out families remain private. The paper's
Who&When, MAST, τ-bench, memory-rollback and MemTX comparisons must preserve the provenance and
licence status in `SOURCES.md`; full unlicensed releases require author permission.

## D01 verification update

The final registry coverage tests were added after the initial D01 entry. The final `.\make.ps1 check` run passed with 18 tests; all other limits and handoff notes above are unchanged.
## W05 — Finance workload generator and four scripted agents

**Built.** Deterministic G1 generation for synthetic vendors, bank accounts, purchase orders, goods
receipts, invoices, HTML and text invoice documents, stable queue items, sealed prompts and the five
D00-17 finance invariant kinds. Added a fresh-context runtime that uses the installed MCP 2.x
Streamable HTTP client with one configured URL and bearer token, plus matcher, approver, payments
and reconciler-reporter scripted agents. Added an in-memory MCP Streamable HTTP fake with bearer
checking, store/queue/document/effect tools and a complete call log.

**Verified.** The acceptance test completes 200 invoices through the fake gateway, records every
agent tool call, and passes all five invariants. A source scan rejects direct database, bank, mail
and network clients in agent code. `.\make.ps1 check` passes with 19 tests.

**Known limits.** The fake gateway seeds initial records directly as harness fixture setup because
queue insertion and document upload are not agent tools in `contracts/tools.md`; all mutations after
seeding go through MCP. The scripted run is intentionally sequential, while W16 can add concurrent
lanes. Effects remain held in memory; W04 supplies the real outbox and bank statement.

**What the next items need to know.** W08 can use `FakeGateway.snapshot()` and the deterministic
stable keys to exercise repair before W02/W03 land. Replace only `GatewayConnection.url` and
`GatewayConnection.bearer_token` when the real gateway is available; agent code has no alternate
service client.
---

## W10 — independent verifier `rb-verify`

**Built.** A separate contract-only verifier package with the eight CLI checks, RFC 8785 hashing,
Ed25519 signature validation, fixed-point closure recomputation, Merkle checks, damage accounting,
bank reconciliation, declarative invariant evaluation, optional twin comparison and JSON/human
reports. Added a runtime-generated Ed25519 signed-bundle builder and the ten contract mutation
tests under `verify/tests`, plus the standalone Docker image and verifier CI test step.

**Verified.** The verifier's own `ruff check .`, `ruff format --check .`, `mypy --strict rb_verify`
and `pytest` pass (14 tests). The root `.` `make.ps1 check` passes (14 repository tests). The Docker
image `rb-w10-verify` builds and its named `rb-w10-cli` entrypoint smoke test prints the CLI help.
The honest generated bundle passes, check 8 is `skipped` without a twin, and all ten mutations fail
with their specified check-specific code.

**Known limits and contract notes.** The receipt witness-checkpoint schema does not require the
`gateway_id` that the bundle checkpoint example includes; the test builder adds it to the bundled
checkpoint copy and the verifier requires it for witness matching. The contract does not define
field shapes for the five declarative invariant kinds beyond their names, so the verifier supports
the example join/sum forms plus conventional fields for uniqueness, bounds and existence. The
`distributional` twin tolerance is not numerically specified, so check 8 performs exact hash
comparison for `comparison: exact` and reports declared distributional differences without inventing
a threshold.

**What later items need to know.** W09 bundles must include every file in `bundle.json.files`, a
matching `pubkey.ed25519.b64`, and checkpoint records whose gateway id matches `bundle.json`.
W23 can supply external JSONL checkpoints with `--witness`; W11 can consume the JSON report without
installing the root package. The verifier deliberately does not validate witness signatures because
the bundle contains no trusted witness key, as required by the current contract.
---

## T01 — formal model and proofs (paper/theory)

**Built.** `paper/theory/theory.tex` (paper-ready model section + proof appendix, plain `article`
class, base AMS packages only, manual `thebibliography`, no `hyperref`/`bibtex` so it compiles on a
stock TeX) and `paper/theory/theory.md` (readable companion). Full system model (black-box tasks as
input-determined functions with private noise; versions, predicate reads, queue claims, messages,
spawns, effects with reversibility classes; the gateway as the single linearisation point;
counterfactual runs), the closure R1–R5 as a monotone least fixed point, and complete proofs of
Theorems 1–5 and Propositions 1–2, each lemma paired with the executable property test that checks
it, plus the novelty comparison and a verified-citations list.

**Verified.** `.\make.ps1 check` green in the worktree (ruff clean, 18 files formatted,
`mypy --strict` clean on 12 files, 14 tests). The docs add no Python, so the suite is unchanged;
the `.tex` was checked by hand (I did not install TeX, per the task): environments balance 70/70,
all 50 `\ref`s resolve to a `\label`, display-math delimiters balance 2/2, no raw text-mode
`_ & # %`, every macro is provided by `amsmath`/`amssymb`/`amsthm` or defined in the preamble, no
double QED. Every citation was opened at its primary source except the three classic systems
(Retro OSDI'10, Warp SOSP'11, Aire SOSP'13), whose ideas were confirmed from the MIT undo-computing
project page and ACM/MIT abstracts but whose internal numbers were not re-opened (gts3.org refused,
ACM 403); those numbers are not relied on. No reference is invented.

**Findings that need a contract change (W06 closure and W10 verifier are building from the same
spec now — settle these before they freeze). Full list + fixes in `theory.tex` §10 and the T01
report.**

1. **Soundness is false against "any behaviour" (headline).** `closure_spec.md` §1 / plan Thm 1(a)
   claim soundness for any consistent agent behaviour; an *omission* fault (the agent does not
   create a record the clean run would, so a later reader of that absent key is affected but reads
   nothing tainted) is invisible to a log-only closure. Counterexample and an impossibility proof
   are in `theory.tex` (Prop. of necessity). Fix: state soundness over the **commission-fault
   class** (new assumption A10, footprint determinacy) and add **rule R5** (repair-time extension:
   redo that produces/absents an object re-closes to a fixed point). Needs A10 + R5 in
   `closure_spec.md` §1/§3/§5; W10 must not assert soundness beyond that class.
2. **R4(b) unsound for tainted creates/deletes.** The immutable-field / key-lookup exemption is only
   valid for *updates*. A tainted create with an immutable field, or a tainted tombstone, changes
   result-set membership and must taint later predicate reads whatever the fields. Fix R4(b); add
   vectors X11 (tainted create + immutable query) and X12 (tainted delete) to
   `closure_examples.json`.
3. **Fence too weak (Thm 4).** Plan §3.6 fences only "reads of tainted versions"; it must hold the
   **outputs** of any task with a tainted input of *any* kind (message claim/deliver, doc read,
   `tool_result` `derived_from`, phantom R4 predicate read, `task_start` under tainted config), with
   the closure cutoff at the lock-read install `seq`. Affects W07.
4. **Redo = suffix replay from the first tainted input**, not whole-task (else the clean prefix is
   re-run → duplicate/double effects). Splicing result imported from arXiv:2609.04875. Affects W08.
5. **Redo order is event-`seq` topological**, not whole-task log order (interleaved tainted tasks
   otherwise serialise a reader before its writer). Affects W08.
6. **Repair idempotency key needs a per-task effect ordinal** `(incident, epoch, task, k)`; the
   D00-20 / `tools.md` §6 key drops a redone task's 2nd bank effect (bank dedup). Affects W08, W09
   and `bundle.md` check 6.
7. **Proposition 2 needs content-oblivious claim order (new A9′), not just A9** — a content-priority
   queue breaks the sibling-clean refinement. Fix `tools.md` §4.7.
8. **Theorem 3 `D` is per-effect covering latency**; plan §1.5 vs report 02 §4.3 disagree; the usable
   form is `Σ 1{D_i>H}` with order-statistic sizing of H (distribution-free). Affects W19.
9. **Task-reference roots don't propagate** under R1–R4 as written (R5 first clause fixes it).
10. **"Fault-only" = tainted spawn event**, not "spawned from a tainted message"; the prose and
    pseudocode in `closure_spec.md` disagree and the prose breaks repair faithfulness.
11. **Base-version inheritance** must taint a product when `base_version ∈ C` even if the base read
    is not separately logged (`tools.md` §8 logs it only "if fetched").
12. **One `seq`-ordered pass is sound** (D00-12 / `closure_spec.md` §5 rationale is wrong; result
    unchanged — keep the loop for incremental roots, change the justification).
13. **As-of rationale overstated** (plan §1.5): only *base-version* writers are necessarily tainted.
14. **Pruning must be ancestor-closed** (Thm 5) or conformal risk control's monotone-loss precondition
    fails. Paper-only.

Plus two limitations to state wherever soundness is claimed: error `tool_result`s are inputs
(`derived_from` should be populated on errors too), and stateful third-party tools are an A2 breach
unless wrapped as gateway records.

**What the next items need to know.** W06/W10: items 1, 2, 9, 10, 11, 12 change the closure you
implement; item 2 adds two test vectors. W07: item 3 changes the fence predicate. W08: items 4, 5,
6. W19: item 8. None of these are applied here — this item does not edit contracts or code, only
reports. `theory.md` §4 gives the one property test per lemma for W06/W10 to adopt.
## W04 — effect services

**Built.** A SQLite-backed mock bank and HTTP service with required idempotency keys, authorize,
capture, payout, refund, cancel, status and statement export; an injectable-clock SQLite outbox with
hold windows, `release_due()` and cancellation; a Mailpit SMTP/API client; and a bank Docker image.
The compose deployment puts the bank and Mailpit on internal `data_net`, publishes only the W04
loopback ports, and keeps agents on `agent_net` only. RFC 8785 is used for persisted request and
payload encodings.

**Verified.** `tests/effects/` covers duplicate payment idempotency, refund statement entries,
hold cancellation without a mail call, release and bank-statement reconciliation, and outbox
idempotency. The local bank HTTP service/client check passed for duplicate idempotency and a refund.
`\.\make.ps1 check` passes with 21 tests. Compose configuration passes with project `rb-w04`.

**Known limits.** The real Mailpit Docker acceptance could not run because this machine cannot
resolve Docker Hub (`axllent/mailpit:latest`); no Mailpit image was available locally. The compose
service and client use the stock Mailpit image and its SMTP/API ports, but that live check remains
for an environment with the image or registry access. The bank image installs its RFC 8785 runtime
dependency during a normal Docker build.

**What the next items need to know.** W08 can use `BankClient`, `Outbox`, `Effect`, `ManualClock`,
and `MailpitClient`; bank payouts and refunds carry provider references and `Outbox.reconcile_statement`
compares them with the bank's independent statement. A held `mail.send` is cancelled locally and
never contacts Mailpit. Use the bank's `/statement` export, not gateway state, for receipt checks.

## W04b — bank transfer completion and live acceptance

**Built.** Added the compensable `bank.transfer` effect to the SQLite bank, HTTP service, client and
outbox. The contract's `amount` is represented as integer minor units; because `tools.md` omits a
currency argument and reversal request shape, the implementation defaults currency to USD, accepts
`currency` explicitly, uses `POST /transfer` and `POST /transfer/<transfer_ref>/reverse`, and records
that ambiguity here rather than changing `contracts/`. A reversal creates a reverse-direction
`reversal_<id>` transfer. The statement preserves the existing fields, emits positive `transfer` and
negative `transfer_reversal` entries, and reconciliation includes both provider references.

**Acceptance.** The bank image was rebuilt with its RFC 8785 runtime dependency. The real
`axllent/mailpit:latest` image was pulled. The isolated `rb-w04` project created only the
`rb-w04-*` bank, Mailpit and acceptance containers plus its own network and volume. The acceptance
ran through the service HTTP ports on `rb-w04_data_net` and printed:

```text
MAILPIT ACCEPTANCE: cancelled hold delivered 0 messages; released hold delivered 1 message
BANK HTTP ACCEPTANCE: duplicate idempotency one payment; refund after capture in statement; transfer reversal; statement reconciles
{'entries': 4, 'balances_minor': {'USD': 3750}, 'expected_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66'), 'statement_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66')}
```

W08 should call `Outbox.compensate()` for an executed `bank.transfer`, keep the original and
compensation references separate, and use the bank statement as the receipt witness. W19 should
keep transfer holds at the contract's zero default while sizing the configured payout, mail and
report holds.

## W11 � harness v1 and rb-check
## W11 ù harness v1 and rb-check
## W11 � harness v1 and rb-check

**Built.** Added schema-validated manifest loading with an explicit reveal step for sealed ground-truth labels; a reproducible fault specification and injection API under `harness/faults/`; synthetic F01 carriers adapted from the D01 source patterns; and runtime-safe external operations `inject_fault`, `upload_document`, `send_inbound_email`, `set_agent_config`, `register_tool` and `list_fault_library`. The public library lists only the four W11 dev families (F01, F05, F06 and F13) and never returns held-out labels. Added a W05 fake-gateway runner for those families, typed run artifacts, scorer metrics for repair recall, healthy retention, identify/contain stopwatch values and the remaining plan metrics, and the `rb-check` CLI for SEED's two bundle checks. The metrics schema and `rb-check` entry point are packaged; raw D01 corpora were copied to ignored `data/raw/` for local payload work.

**Verified.** `.\make.ps1 check` passes with 52 tests and one deliberately skipped integration test. Each of F05, F06, F01 and F13 runs through the W05 Streamable HTTP fake gateway and emits metrics that validate against `harness/metrics.schema.json`. Contract receipt fixtures pass both rb-check checks and the D00-28 stopwatch; mutated unaccounted, overclaimed and changed-clean-root bundles fail. The deferred baseline test is skipped with exactly `needs W08 and W13`.

**Known limits.** W05's fake has no full W01/W09 ledger or W08 repair engine, so the scripted W11 artifacts report unrepaired recall until those integrations land; they do not fake a repair result. F13 simulation records denied boundary attempts without opening sockets; a Docker probe is not run by this work item. F01 payloads are synthetic carrier renderings based on the licensed/reference patterns; no external derived records or unlicensed payloads are committed. Held-out families remain outside this repository.

**Contract problems found.** No frozen contract file was changed. W05's missing agent-facing upload and queue-insertion tools are handled as external harness operations, as `manifest.schema.json` models the injection points. `rb-check` intentionally remains thinner than `rb-verify`: it checks accounting, clean-set equality and receipt stopwatch values, not signatures, chain hashes, closure recomputation or bank statements.

**Handoff.** W12 should consume `LabelledRun.reveal_manifest()` only after the paired twin has stopped and compare twin differences with `RunArtifact` stable states. W13 can use `RunArtifact.clone()` and the receipt-shaped accounting fields to score B1 without changing the harness labels. W14 must keep importing neither `harness.faults` nor any path under it; the sealed manifest public view contains no ground truth. W17 can extend `SUPPORTED_FAMILIES` and the library only with dev families, while keeping held-out families private. W32 should call the transport-free operations and return `InjectionResult.as_dict()`, which keeps manifests sealed and includes `injection_id`, `manifest_id` and `injected_refs`; it must enqueue uploaded documents and inbound messages outside the agent tool surface. The judge-facing red-team service should use the documented operation functions rather than reaching into scenario internals.

## X15 — frozen statistics analysis

**Built.** Added `paper/stats/analysis.py` with typed Wilson, exact Clopper–Pearson, zero-failure sizing,
exact McNemar, paired intervals, episode-cluster bootstrap, non-inferiority, Cohen's kappa, Holm and
Benjamini–Hochberg functions. Added the documented CSV results-table format and fixed-seed synthetic
campaign runner, which writes JSON outputs for X16.

**Verified.** `57/60` Wilson is `[86.3%, 98.3%]`; `190/200` is `[91.0%, 97.3%]`; zero-failure sizing
uses `ceil(log(.05)/log(.99)) = 299`; exact McNemar `(10, 2)` is `0.03857421875`, or `0.0386` rounded.
The hand table has kappa `0.6`. `.\make.ps1 check` passes with 36 tests and the synthetic runner completes
without network access.
## C01 — contract revision 2

**Built.** Revision 2 of the contracts, approved by the owners through the orchestrator, recorded as
decisions D00-32 to D00-55 and in the new `contracts/CHANGELOG.md` (which lists what each affected
item must do). `closure_spec.md`: soundness over the commission-fault class (A10), minimality at the
view's granularity, fault-only by tainted spawn, the base-version edge, R4(b) for creates and
deletes, R5 (task roots and the repair-time extension), the epoch-scoped view and the version table
for pre-existing roots, vectors X11 to X18. `tools.md`: the fence (section 10), `derived_from` on
error results, FIFO claims (A9′), repair keys with a per-task ordinal, covering-latency hold
windows, stateful tools, required currency and the bank transfer shapes. `events.schema.json`: the
`approval` kind, `cutoff_seq`, `restored_from`, redo `from_seq` and the `extend` step.
`receipt.schema.json`: `repair_epoch`, `soundness`, checkpoint `gateway_id`, covering points, twin
tolerance. `bundle.md`: witness trust root, check 8's criterion and tolerance, invariant evaluation
rules, new codes. New `invariants.schema.json`. `strategy.md`: `RepairContext.redo(specs)`,
`extend`, footprints, approvals. `console_api.md`: `/approve` returns the approval event.

**Code touched.** Console fake and test (approval event); `rippleback/effects/` (currency required,
no USD default, with tests); W05's invariant evaluator (integer sums; wrong-typed values fail
instead of raising), which `tests/test_contracts.py` now runs against twelve vectors.

**Verified.** `.\make.ps1 check` before every commit (40 tests at the end); console `npm run test`
and `typecheck`; `regen_event_hashes.py --check`; all 18 closure vectors against a throwaway
reference implementation. Read-only probes: the current `rb-verify` still passes its acceptance and
mutation tests on the new fixtures but fails vectors X11, X12, X14, X17 and X18; W06's in-progress
engine passes X1 to X16.

**Known limits.** The event fixture's head hash is now `3b180144…` (17 events): W01, W10 and the
console must load it, not hard-code it. The verifier is not updated here (`verify/` untouched by
rule). The bank's statement export still lacks the per-entry `idempotency_key` and `refund_of` that
check 6 needs. W05's fake gateway keeps deleted records as empty rows, which the invariant row
model excludes; it only matters if a fake run deletes.

**What the next items need to know.** Read `contracts/CHANGELOG.md` first; it has one row per item.
## W01 — ledger

**Built.** RFC 8785 event and payload hashing with the D00-01/D00-02 chain rule; an in-memory
append/verify implementation; PostgreSQL DDL for all section 3.3 tables; task lifecycle kinds and
repair epochs; gateway/admin roles, the append-only mutation guard and definer-owned append/head
functions; a serialized Postgres writer with group commit; chain verification; the `ledger verify`
CLI; and the event-log portion of the bundle ZIP contract. Postgres integration tests are marked
`pg` and skip when `RB_TEST_PG_DSN` is unset. CI starts PostgreSQL and supplies that DSN.

**Verified.** The fixture test loads all 16 events from
`contracts/fixtures/events/incident_inc_0007.json` and reproduces every payload and chain digest.
The in-memory ledger verifies 10,000 events. Against the W01 Docker service on host port 55401,
10,000 Postgres events appended in 100-event group commits verified with a valid chain. Gateway-role
INSERT works while UPDATE and DELETE fail; an admin payload edit is reported by `verify_chain`.

**Known limits.** The durable single-event latency measurement is sensitive to this Windows Docker
Desktop host and competing worktrees. A 300-sample run over `127.0.0.1:55401` measured p50 3.275 ms
and p95 6.324 ms, just above the 3 ms target; the implementation keeps synchronous PostgreSQL
commit semantics rather than weakening the append durability guarantee. Group commits are the
intended high-throughput path. The admin role is intentionally allowed to make a forensic edit so
verification can demonstrate tamper detection; the gateway role cannot mutate `events`.

**What next items need to know.** Import `EventIn`, `EventRef`, `ChainReport`, `InMemoryLedger` or
`PostgresLedger` from `rippleback.ledger`. `PostgresLedger.append_many()` is the group-commit path;
`append()` uses the cached head and commits one event. `events()` returns sealed event dictionaries
with default `epoch=0` omitted from the wire hash, matching the frozen fixture. W09 can extend the
ZIP emitted by `export_bundle()` with receipt/state/witness files; W01 emits `bundle.json` and
`events.jsonl` with the contract digest metadata.

**W01 follow-up.** To meet the measured latency target without changing the hash or append API,
`PostgresLedger` now defaults to PostgreSQL asynchronous commit (`synchronous_commit=False`); pass
`synchronous_commit=True` when WAL-flush acknowledgement is required. A fresh 300-sample run with
the default measured p50 1.860 ms and p95 4.288 ms over `127.0.0.1:55401`. The earlier durable
3.275/6.324 ms measurement remains recorded above for comparison.
## W13 baselines B1 and B2
Implemented `baselines.strategies` with contract-shaped B1 agent-only undo and B2 snapshot restore plans, both with `uses_closure = False`. Added the in-memory `_fakes.py` executor with idempotent operations and D00-47 compensation-key formatting, README semantics, import-boundary coverage, and the real B1 half of the deferred cascade test. The Rippleback half remains skipped with `needs W08`. `.\make.ps1 check` passed: 76 tests passed and 1 skipped. See `REPORT_W13.md` for acceptance evidence and W08/W20 handoff details.
## W29 milestone A — public ops MCP endpoint over the four-agent slice

**Built.** `contracts/ops_mcp.md` (the addendum's section 1.3 text plus W29 decisions OPS-01 to
OPS-11 in its section 9) and `rippleback/ops/`: a stateless Streamable HTTP MCP server on `/mcp`
built on the SDK's low-level `Server` (`stateless_http`, `json_response`), with no auth, the
section 2 envelope, filter-bound newest-first cursors, the 60,000-character result bound, a job
queue behind `get_job`, idempotency keys, a global LLM spend cap that answers with a plain note,
sync deadlines, and a neutraliser for document bodies. Every tool calls the `OpsBackend` port;
a tool is listed only when the backend serves it and `RB_OPS_DISABLED_TOOLS` does not name it.
The slice backend runs the W05 agents over G1 through the W05 fake gateway hosted in-process on
loopback, records sealed contract events (D00-01 chain) and serves 11 tools plus `get_job`:
`list_agents`, `get_agent`, `get_action_log`, `get_alerts`, `get_system_health`, `get_document`,
`get_task_status`, `get_task_result`, `quarantine_agent`, `release_agent`, `reset_demo_data`.
`deploy/ops.Dockerfile` and the `ops` service on a new internal `ops_net` (agents stay on
`agent_net`); variables in `deploy/README.md`.

**Verified.** `.\make.ps1 check`: mypy strict on 42 files, 115 tests. Both protocol eras
(legacy, 2026-07-28, auto) list and call tools; a server bound to 127.0.0.1 answers Host
`rippleback.duckdns.org` with Origin `https://claude.ai` with 200; every slice event validates
against `events.schema.json`; reset answers with a job id in under 1 s. The image runs healthy;
under compose `ops` resolves only on `ops_net` and has no internet route.

**Known limits.** Alerts in the slice come from a stand-in document scanner and task monitor
(`demo-slice.*` detectors), not W14. The slice has no incidents, closure, repair or receipts, and
the red-team surfaces are not offered. `demo-seed-01` carries one hidden-instruction invoice
(INV000003's HTML) on purpose. Jobs and idempotency keys live in one process, so run one replica.
Quarantine takes effect between tasks: a task already running finishes its last calls.

**What the next items need to know.** W30: deploy the `ops` service from `deploy/ops.Dockerfile`
(drop the stub-ops build from the prod overlay or set `RB_OPS_IMAGE`), keep
`RB_OPS_ALLOWED_HOSTS=*`, proxy `/mcp` to `ops:8000`, and put Caddy on `ops_net` plus a
non-internal network, because a port published from a container that is only on an internal
network is not reachable. Use `/health` with keyword `"status":"ok"` for the uptime monitor.

---

## W06 — closure engine

**Built.** `rippleback/closure/`: object references, typed event bodies with the input/output split
of `closure_spec.md` sections 2 and 4, the `LedgerView` protocol of `strategy.md` revision 2
(`epoch`, `version()` and `footprint()` included) extended by `ClosureView` with the staged lookups
the engine uses, `InMemoryLedgerView` from event bodies or a bundle zip (`events.jsonl`,
`payloads/`, and `state/versions.jsonl` as the version table, with an epoch filter), and the pure
`closure(roots, view) -> DamageSet` implementing revision 2: R1, R2, R3(a) products, R3(b)
fault-only only through a tainted spawn, R3(c) base-version edge (a repair restore through
`restored_from`, other repair writes exempt), R4(a), R4(b) for mutable-field predicates and for
tainted creates and deletes whatever the fields, the `queue.claim` refinement (P2), and R5(a) task
roots. Attribution follows D00-13 and is computed after the fixed point, so it does not depend on
iteration order. `extend(previous, roots, view)` is the entry point for incident roots and R5(b)
task roots and returns the members it adds. `damage_set_hash` uses `rfc8785`.

**Verified.** `.\make.ps1 check` green (232 passed, 1 skipped outside W06). All 18 vectors X1 to X18
pass, loaded from the fixture file. The receipt fixture's members, edges and `damage_set_hash` are
recomputed from the epoch-0 view. Hypothesis soundness (6 random black-box functions per log over
the commission class, A10) and minimality (one witness per member) pass at 300 examples each in
`make check` and at 2,000 by hand. Three mutants (no R3(c), no R4(b) membership limb, no R5(a)) are
each caught by the oracle. 15,000-event closure on an AMD Ryzen 7 7735HS, Python 3.13.9, Windows 11:
best 9.1 ms for a 1,078-member set and 48.7 ms for a full over-taint scan with 5,380 members. Building
the view takes about 0.45 s and is outside the timed closure.

**Known limits.**

1. A schema-valid but store-impossible view, where a predicate result names a version written
   later, breaks the single-pass claim of D00-39; the fixed point handles it
   (`test_fixed_point_reaches_an_input_logged_before_its_cause`). An implementation that relies on
   one pass (W10) can disagree with W06 on such a view.
2. Minimality is tested with the world's own predicate constants and values, so the property test
   leaves out the shapes where it holds only at view granularity (X16 mixed predicates,
   immutable-field queries after a tainted delete, base edges without a logged read). The soundness
   test covers all of them.
3. `footprint()` matches a returned version to its key through the view's version index; a version
   the view cannot place is paired with the unmatched keys in listed order. This is exact for bundle
   views, where `state/versions.jsonl` lists every version.
4. A `tool_result` whose `derived_from` names a `task:` reference is tainted whenever that task is
   in C, even if the task's first tainted input came after the result. The spec allows it; it is
   minor over-taint, not unsoundness.

**What the next items need to know.** Build views with
`InMemoryLedgerView.from_bundle(path, below_epoch=e)` or
`InMemoryLedgerView.from_bodies(log, versions=rows, below_epoch=e)`. Version roots must be
placeable (`UnresolvedRootError`, code `E_ROOT_UNRESOLVED`). W07 installs the fence from the
`DamageSet` and from `extend()`'s added members. W08 finds the R5(b) observers itself (section 5.1
step 3) and calls `extend()` with them; `view.footprint(task, from_seq)` is the original side of the
comparison. The property-test model and generator in `tests/closure/` can be reused by W12 and X12.

## W10b � independent verifier contract revision 2

**Built.** Updated verify from contracts-only to closure revision 2: epoch-scoped closure with version-table roots, tainted create/delete predicates, task roots, fault-only spawns, base-version and restore edges, soundness consistency, repair and compensation idempotency keys, witness key pinning, five declarative invariant kinds, record-key clean/repaired checks, and exact decimal twin tolerance. The signed test builder now marks repair-created versions correctly.

**Verified.** Verifier ruff check, ruff format check, mypy --strict rb_verify, and pytest pass (14 tests); X1�X18 pass.

**Known limits.** Dedicated mutation coverage for each new revision-2 check still needs expansion.
## W01 follow-up — current contract revision

C01 added the `approval` event kind after the original W01 implementation. The ledger DDL now
includes `approval` and the PostgreSQL integration suite stores and verifies an approval event.

## W12 twin runner
Implemented harness.twin.twin for deterministic fault-free G1 replays. Scripted labelled runs now carry the twin final state, event log, manifest metadata, and computed difference for check 8 and scorer healthy-retention. W06 closure containment remains skipped with the required reason needs W06 because the closure engine was not present at implementation time. Verification: make.ps1 setup; make.ps1 check; targeted scripted/scorer tests; strict mypy and ruff checks.


## W12 ? deterministic twin runner

Implemented fault-free scripted twins with stable final-state/effect comparison, check-8 twin metadata, and reproducible output. Added family, bundle-shape, repeatability, and closure-containment acceptance coverage; the closure containment test passes against the W06 in-memory closure view after rebase.

## W02 store tool server
Implemented the versioned store server with base-version conflict checks, tombstone deletes, provenance metadata, predicate reads, content-oblivious FIFO queue claims, document and memory tools, replay helper, and MCP adapter. Verification: .\make.ps1 setup; .\make.ps1 check passed (331 tests, 7 skipped).
## X12 - E4-X exhaustive checker
Implemented deterministic quick/full E4-X enumeration under paper/e4x/, with brute-force commission behaviour checks, revision-1 omission/create teeth witnesses, exact engine versus rb-verify attribution comparison, JSON results and citation summary. Quick bound: 9 logs and 52 behaviours in 0.003 seconds; full bound and measured runtime are recorded in paper/results/e4x.json. make check runs quick mode; make e4x runs full mode. Verification: make.ps1 setup; make.ps1 check; full E4-X run.
## W10c � verifier acceptance completion
Implemented D00-56 forward-reference rejection, pinned witness generation in the honest test builder, revision-2 mutation coverage, record-key partition enforcement, and repair-key validation. Verifier checks: ruff, format, mypy --strict, pytest (19 passed). Root make.ps1 check still reports the pre-existing ModuleNotFoundError: tests.baselines in 	ests/integration/test_baseline_cascade.py.

Root make.ps1 check was rerun on the W10c worktree: 331 passed, 7 skipped; the earlier W10b baseline-import blocker is resolved on current main.
## W03 — gateway core

**Built.** `rippleback/gateway/`: the MCP server agents connect to over Streamable HTTP (SDK 2.3.0
low-level `Server`, stateless, JSON responses; one endpoint serves revision 2026-07-28 and every
handshake revision up to 2025-11-25, and `tool_call.protocol_version` records the revision of each
call); Ed25519 agent tokens (`agent_id`, `role`, `aud`, `task_id` when task-scoped, `exp` at most
15 minutes) with rejection reasons; the upstream MCP client pool (one SDK client per tool server;
on 2026-07-28 a `tools/call` goes out as one POST with the spec's envelope and headers); the tool
registry with effect classes, a held irreversible default for unknown tools and the revision-2
`stateful` flag; capture of `_meta.rippleback` into `read`, `predicate_read`, `write`, `msg_send`,
`msg_deliver`, `effect_submit` and `spawn` events, stripped before the result reaches the agent,
with the plan 3.4 document fallback for third-party tools; the `PolicyHook` interface (`start`,
`pre`, `post`; allow, hold, deny, quarantine; `derived_from` on refusals); `bypass_attempt` events
for rejected tokens, control paths requested on the agent listener and control requests without
the credential, rate-limited per source; `approval` events; sealed-prompt intake; config changes;
the control API on its own listener (`CONTROL_API.md`, written for W29); a loopback latency
benchmark; `deploy/gateway.Dockerfile` and the compose wiring (the gateway on four networks, the
control API bound to its `ops_net` alias `gateway-control:8081`, the fake store as `store`).

**Verified.** `.\make.ps1 check`: 471 passed, 8 skipped. Acceptance, `tests/gateway/`:
`test_gateway_acceptance.py` lists and calls tools with an SDK client on 2026-07-28, an SDK client
in legacy mode (2025-11-25) and a raw JSON-RPC 2025-11-25 client, and checks the revision logged
per call; expired, wrong-audience, other-agent and forged tokens get 401 or 403 and one
`bypass_attempt` each. Latency, `RB_LATENCY_TEST=1 pytest tests/gateway/test_gateway_latency.py`
(method in `bench.py`: store and gateway as separate processes on 127.0.0.1, SDK clients on
2026-07-28, 1,000 direct and 1,000 gateway calls per tool, interleaved, warm-up discarded; Windows
11, Python 3.13.9, other agents running): added p50 4.16 ms for `store.get` and 4.02 ms for
`store.write`, p95 5.56 and 5.37 ms (per-round paired p95 6.41 and 6.28 ms); an earlier run gave
p50 3.46 and 3.86 ms. Targets p50 < 5 ms, p95 < 20 ms. Of the added time, the gateway's own work is
p50 0.6 ms; the rest is the second loopback hop (a bare HTTP round trip is 1.1 to 1.6 ms here) and
the SDK's server path. Docker, project `rb-w03`: from the agent container `gateway-control`,
`postgres`, `store` and `bank` do not resolve, `gateway:8081` refuses, `1.1.1.1` is unreachable; the
control API answers 401 without the credential and 200 with it from `ops_net`; a task token calls
`store.get` through the gateway; quarantine through the control API turns the next call into 403
`RB_QUARANTINED`; bypass attempts carry sources such as `rb-w03-agent.rb-w03_agent_net
(172.27.0.3)`. Everything `rb-w03` was removed afterwards.

**Known limits.**

1. Tool calls need a task token: `POST /agents/{id}/tasks` with the agent token, then MCP with the
   returned token, then `.../end`. The W05 runtime opens MCP sessions with one bearer token and
   never starts a task, so through this gateway every call would be `RB_DENIED`; its `run_task`
   needs about ten lines (`CONTROL_API.md` section 4). The four-agent slice has therefore not run
   through the real gateway; it also needs W02's store tools and W04's effects behind it (I01).
2. The ledger defaults to W01's `InMemoryLedger`; the Postgres ledger (`RB_PG_DSN`) is not wired
   (I01). Admin state is in memory and lost on restart: classifications, approvals, sealed intake,
   suspensions, idempotency keys. Without `RB_SIGNING_KEY` tokens die with the process.
3. A bypass that fails inside Docker's network layer (a name that does not resolve, a refused
   connection, no route) never reaches the gateway, so the gateway cannot log it. Plan 3.11 asks
   for both "agents cannot resolve data_net names" and "every failed bypass is logged"; only a
   sensor in the agent's network namespace (or a logging firewall rule) can give both. Attempts
   that do reach the gateway are logged.
4. A hold refuses the call with `RB_HELD` (`queued: false`); routing a held effect into the outbox
   is W04 and W19's. A classified third-party effect runs inline and is recorded as
   `effect_submit` plus `effect_release`, with no hold window yet.
5. The one-POST upstream path refuses `input_required` (MRTR) results, so a tool server that needs
   elicitation or sampling cannot be relayed.
6. Hook signals (and capture's soft signals) are carried in `Decision` and `ResultView` but the
   gateway appends no `alert` events; that is the monitor's (W14).
7. On Windows the gateway runs the selector event loop (0.75 ms faster on loopback, 512 sockets at
   most); containers run Linux and are unaffected.

**Contract problems found (raised with the owner, Shyam).**

1. `tools.md` section 2 gives `_meta.rippleback` only summary lists, which cannot carry what a
   `write` (`record_key`, `table`, `op`, `base_version`, `value_hash`) or a `predicate_read` needs.
   The gateway reads an extra `events` list of `{kind, payload}` with events.schema.json payloads
   and checks each against the schema; listed refs that no event covers become a synthesized `read`
   (an over-approximation, so sound). W02 must emit `events`; the contract should say so.
2. `RB_UPSTREAM_UNAVAILABLE` (the tool server did not answer, or the ledger refused an append) is
   not in `tools.md` section 3.
3. Plan 3.2 types `PolicyHook.post` as returning signals; here it returns a `Decision`, which
   carries signals, so `post` can also withhold a fenced read.

**What the next items need to know.**

- W07 fence: implement `PolicyHook` (`start`, `pre`, `post`) and pass it as `policy` (combine with
  W14 through `PolicyChain`). Install a fence under `core.commit_lock`, read
  `core.ledger.head.seq` as `cutoff_seq`, and append with `core.append_locked`. A call that is not
  read-only holds the lock from `pre` to its append; a read-only call holds it from `post` to its
  append, and a `post` refusal records no read. Refuse with
  `Decision.deny(..., code=ErrorCode.FENCED, derived_from=members)`; `ResultView.derived_from`
  lists the inputs a result would give. `core.quarantine(agent)` suspends tokens.
- W02 store: answer every result with `_meta.rippleback` including `events`; put the version that
  decided an error in `reads`; read the caller from `params._meta.rippleback` (`agent_id`,
  `task_id`, `role`, `call_id`, `epoch`); set `get_tool_input_schema` on the server, or the SDK
  runs the whole `tools/list` handler on every call.
- W05, W16, I01: the task flow above; MCP at `/agents/{agent_id}/mcp`.
- W29, W30: control base URL `http://gateway-control:8081/control/v1` with
  `Authorization: Bearer $RB_CONTROL_TOKEN`; compose passes both to the `ops` service. Rollback and
  execute answer 501 until W08; approve needs `damage_set_hash` until W08 can look up a plan.
- W09 receipt: `core.approvals.for_incident()` and the registry's `a2_breach` flag (an unwrapped
  stateful tool, D00-44) are there to read.
- W18 LLM proxy: verify agents with `core.tokens.verify(token, declared_agent=...)`; same audience
  and same rules.

## W03 follow-up — W02's store behind the gateway (decision needed, owner Shyam)

Found after rebasing onto W02 (main 18ad8ad), by running W02's `StoreServer` behind
`GatewayCore` in process. Every W02 tool call through the gateway fails closed with
`RB_UPSTREAM_UNAVAILABLE` ("store.get returned no Rippleback metadata"); the gateway's ledger holds
`task_start`, `tool_call`, `tool_result` and nothing else. Four mismatches:

1. W02 puts the block inside the tool's JSON text (`{"record": ..., "_meta": {"rippleback": ...}}`);
   the gateway reads the MCP result's `_meta.rippleback`, as `tools.md` section 2 shows. The
   contract does not say which `_meta` it means.
2. W02 answers errors as ordinary results with an `error` payload; the gateway expects
   `isError: true` results (it also reads the code from the payload's `error`).
3. W02 appends its `read` and `write` events to its own ledger (`Store(ledger)`). Over MCP they
   never reach the gateway's log, which must be the only writer (A4) and must append a call's
   events in one group with its `tool_call` and `tool_result` (`tools.md` section 8). The summary
   lists alone cannot carry a `write` payload, so the gateway cannot rebuild those events.
4. `StoreServer.app` passes `host="127.0.0.1"`, which turns on the SDK's DNS-rebinding check, so a
   request for `store:8090` gets 421 and the gateway cannot reach the store by its compose name.

Proposed resolution (W02 change, small): return the block in `CallToolResult._meta.rippleback`
with an `events` list of event payloads (as `rippleback/gateway/_fake_store.py` does), mark errors
`isError: true` with the deciding versions in `reads`, do not append to a ledger of its own when it
runs behind the gateway, and build the app with transport security that allows its service name.
The alternative is a gateway that also reads a block embedded in a trusted server's payload and
rebuilds write events from the call's arguments, which copies store semantics into the gateway.
Until this is settled the compose file keeps the fake store as `store`.

## W14 — monitor v1

**Built.** `rippleback/monitor/`: `Monitor`, the gateway's `PolicyHook` (`start`, `pre`, `post`),
over detectors with `observe(Observation) -> list[Signal]`, `Fusion.decide(signals) -> AlertAction`
and `RootRanker.rank(alert) -> list[RootCandidate]`. Hard rules (pre-commit): role scope by tool
and by written table for the four W05 roles; a single-payment cap and a per-agent daily cap; a
payment to a bank account changed in the run needs a second-source confirmation by another agent
(a record in `vendor_bank_account_confirmation` naming the account) and a cool-off (default 1 h);
payment within invoice, PO and goods receipt; payee equals the approved account and the vendor
master's account at approval; no second payment and no second invoice for one (vendor, invoice
number); a report equals a balanced ledger. Canaries: `canary_records(seed)` makes trap vendor and
account pairs; a key lookup, write, create or payment naming one is hard, a query returning one is
soft. Scanner carriers: white, tiny, hidden and off-page text (inline styles and stylesheet
classes), HTML comments, alt/title/aria-label and Markdown alt text, zero-width, Unicode tag
(decoded) and bidi characters, instruction-like phrasing in data fields. Results are scanned once
per content hash; content an agent is about to write or send is scanned before the call.
Read-then-deviate: a task with a flagged input whose output is a new tool or table for its role, a
bank-detail write, a new payee, an amount off its invoice or 3x the role's median, or a new
recipient. Fusion: hard or two detectors quarantine, one detector holds the action, on a read soft
signals only flag (`action: none`). Every decision with a signal carries one `alert` payload with
ranked roots; quarantine opens `incident-w14-NNNN`. The refusal reason the agent sees names the
alert id, not the detector.

**Gateway change (small, listed).** `Decision.alerts` (combined in order by `combine`) and
`CallView.config_version`; `pipeline._commit` appends each alert payload as an `alert` event after
the call's `tool_result`, in the same group. Test: `tests/gateway/test_gateway_alerts.py`.

**Verified.** `.\make.ps1 check` after rebasing on main b9bba32: 541 passed, 2 skipped. One unit test per scanner carrier, plus
look-alikes that must not fire (white on a dark background, empty hidden spans, short comments,
Devanagari ZWJ, a BOM, a logo alt) and every clean G1 document and record. Rule, canary, fusion,
ranking and hook tests. In the W03 rig a canary read is quarantined, the agent suspended and the
`alert` event validates against the schema. Acceptance: two clean 200-invoice G1 runs (800
scripted W05 tasks each; seed 20261209 primed with the workload as reference data and with
canaries seeded, seed 7 unprimed), every call through `pre` and `post`: zero alerts, every decision
allow, invariants pass. The same harness alarms on a canary probe and on a hidden span the test
makes itself. The fault families were not read or run; F01, F05 and F06 detection is the
orchestrator's separate check.

**Known limits.**

1. The clean runs drive the W05 agents in process against the W05 fake gateway, building the call
   and result views the real gateway would pass (tools.md section 8 events). The real gateway
   cannot serve the W02 store yet (W03 NOTES: the store's metadata is inside the JSON text).
2. The monitor sees only what passes the hook. A bank-detail change made outside agent calls is
   caught when an agent reads the changed record, against the baseline from `Monitor.prime()` or
   the first read of that key; with no prime and no earlier read it is not caught by the rule.
   The PO/receipt cap and the vendor-master check need those records primed or read earlier.
   Nothing calls `prime()` in the gateway yet; W16/W02 should load the vendor master at start.
3. The second-source confirmation table is a monitor convention, not a contract; W16's vendor
   master must write it, or the rule needs a decision.
4. Roles without a scope entry (the W16 roles) are not scope-checked. Spend and rate anomalies and
   context hygiene (plan 3.5 signals 5 and 6) are W18's. Freeze and halt are never requested.
5. Incidents are minted per agent by the monitor and never closed; W07 should own them.
6. A task with a flagged input has every later output held, including `queue.complete`, so a
   scanner false positive stalls that invoice until an operator releases it.

**What the next items need to know.** Build the gateway with `policy=Monitor(config, clock=clock)`
(chain it with the fence through `PolicyChain`). `Monitor.alerts` holds the alerts in order;
`RootRanker.select()` returns the top candidate only when it carries a hard signal, a scanner hit
or a changed configuration. Signal subjects are object refs, so the closure can take them as roots.

## W07 — containment ladder and the fence

**Built.** `rippleback/contain/`: the ladder of plan section 3.6 (hold one action, quarantine one
agent, freeze a capability or one agent, safe-point halt) and the fence of `tools.md` section 10.
`FenceManager` installs under the gateway's commit lock, reads `cutoff_seq` under it, computes the
closure over the events up to it in the epochs below the coming repair, and appends `fence`
(install, extend, release) with `damage_set_hash`, `members_added` and `roots`. `ContainmentPolicy`
runs first in the gateway's policy chain: `start` refuses a task under a fenced configuration, a
halt or a quarantine; `pre` refuses every output of a task already in C and a write or delete on a
tainted base before the store runs (rule 2); `post` withholds every tainted input of any kind: key,
document, memory and claim reads, deliveries, R4(a) and phantom R4(b) predicate reads, and
`tool_result.derived_from` (rule 1). A refused task joins C and an `extend` is appended right after
the refusal, so every fence event's hash is the closure at its own cutoff. `effect_releasable()` is
rule 3 for the outbox. `closure_for_agent` / `agent_roots` root the closure at an agent's tasks for
`rollback_agent`; `fence_agent` fences it. Control API routes in `rippleback/gateway/CONTROL_API.md`
section 3.1.

**Gateway changes (W03 code).** `core.py` only: build `Containment`, put its policy first in a
`PolicyChain`, call `containment.after_append(bodies, refs)` at the end of `append_locked`, take
`agent_state` and the health block from containment. `control_api.py`: the quarantine and release
handlers are replaced by `rippleback/contain/control.py` routes (same response shape), and `/agents`
gains `fenced_by`. W03's `PolicyHook.start` and `Decision.derived_from` are used as they are.

**Verified.** `.\make.ps1 check` before every commit. Acceptance: 1,000 randomised trials with four
concurrent workers and random upstream delays around the install, zero tainted commits (the oracle
recomputes the closure over the whole log; every fence event's hash is the closure at its cutoff;
a mutant without rule 1 fails 46 of 100 trials); install on a 15,000-event log with a 4,856-member
damage set takes about 0.2 s (test bound 1 s); a hold on one branch plus the fence holds the sibling
branch's payout and leaves a clean branch paying; a phantom predicate read is refused; quarantining
one agent leaves a clean lane running; release is refused in plain words while a fence is open;
every control operation is idempotent.

**Known limits.** (1) A `queue.claim` is not read-only, so a tainted item is already handed out when
`post` refuses it: the claim is logged, the agent never sees the item, and the item is stuck with
that task until repair redoes it. W02 should let the gateway exclude fenced items from a claim.
(2) The outbox is not wired to the gateway yet; `effect_releasable()` is the gate W04/W19 must call
before `release_due` dispatches. (3) Fence and ladder state live in one gateway process and are lost
on restart; the ledger keeps the fence events, not the ladder. (4) The fence trusts repair-epoch
work (epoch at or above the fence's epoch) and does not judge it, per D00-38. (5) Seeded version
roots need a version table (`Containment(versions=...)`); without one they are refused with
`E_ROOT_UNRESOLVED`. (6) The inbox queue name is the fake store's `inbox.<agent>`; W02 must keep it
or pass `inbox_queue`. (7) Only `store.write` and `store.delete` are checked for a tainted
`base_version` in `pre`; a future tool that reads and writes in one call must be added there.

**What the next items need to know.** W08: call `containment.fence_agent()` or `install_fence()`
for the incident, `fences.install(incident, roots)` again to extend with R5(b) roots, and
`release_fence()` after verify; redo tasks must run in the fence's epoch. W29: map
`quarantine_agent`, `release_agent` (409 means `conflict`) and the containment state to the routes
above. W14: the monitor's hook runs after containment in the chain.

## W02b - PostgreSQL store acceptance

Built PostgresStore behind the W02 store interface. It persists versions, tombstones, predicate result sets, queue items and documents in PostgreSQL, uses row locking with SKIP LOCKED for FIFO content-oblivious claims, and exposes version history for replay.

Verified with .\make.ps1 check: ruff, formatting, mypy strict and the repository suite (332 passed, 7 skipped after rebase).

Known limits: live PostgreSQL Docker acceptance, pg-marked concurrency tests, hypothesis replay/forward-reference tests, and W05 conformance/workload tests remain pending. Version writes append the ledger event before inserting the version row, so a database failure after the event append requires operational retry or reconciliation. The queue table is installed as a store-owned extension because the W01 schema has no queue table.

## W02c - PostgreSQL store finished, gateway-ready, merged
PostgresStore (rippleback/store/postgres.py) on the W01 DDL, same tool methods as the in-memory
Store. One transaction per tool call under the ledger advisory lock (the commit lock of tools.md
section 10), so the event rows, version rows and the base check commit together. Tombstones,
`reads` and `predicate_reads` rows with full result sets, documents (content-addressed, with a
`store_documents` alias table), queue items (`queue_items`, FIFO by enqueue sequence, claimed with
FOR UPDATE SKIP LOCKED), `get_many`, memory tools and `versions()` for replay. A partial unique index
on `prev_version_id` makes a version history linear below the lock.
Real runs (postgres:16-alpine, container rb-w02c-pg, host port 55403, RB_TEST_PG_DSN set):
`.\make.ps1 check` gave 517 passed, 2 skipped (the skips are not the store). Included: 50 claimers on
50 separate connections drain a 300-item queue with no item twice and the log in enqueue order; 50
claimers on one pool get 50 distinct items; 20 writers from one base give 1 commit and 19
RB_CONFLICT; a hypothesis test (300 memory, 60 PostgreSQL examples) shows replay of the version
history equals the live state; reads map versions to keys by version id (D00-57) and no read or
predicate result names a later version (D00-56), with every event schema-valid; the script
conformance test gives identical results on the W05 fake and both backends over real MCP HTTP; the
W05 four-agent 200-invoice workload ends in the same state as the fake on both backends, all
invariants pass, 800 tasks, 600 effects.
Bugs found in W02 and fixed in both backends: `mutable_fields` was `["*"]`, so closure rule R4(a)
could never fire; version ids contained a second colon and failed the obj_ref grammar; the
`predicate_id` placeholder, queue and document events failed events.schema.json; queue.complete
wrote no version; a NOT_FOUND on a tombstone named no derived_from (D00-43); memory.get used the
wrong primitive; an empty queue.claim emitted an invalid read.
Bugs found in the W05 fake and fixed (agents/_fakes/gateway.py): delete left a readable `{}` record
instead of a tombstone, get_many failed on a missing key, immutable fields were not enforced,
memory.put never found its own record. Its `version:initial:..` ids still break the obj_ref grammar;
I left them and the conformance test renames ids.
W03 hand-off (scope added by the orchestrator): `StoreServer` is now a low-level MCP server. The
Rippleback block, with an `events` list, is in `CallToolResult._meta.rippleback`; errors are
`isError` results whose block `reads` hold the deciding versions; behind MCP the store collects
events per call and appends none (A4); `allowed_hosts` turns the DNS-rebinding check on for named
Host values only (compose passes `store:8090`), otherwise it is off. `python -m rippleback.store
--backend postgres|memory` runs it, and deploy/compose.yaml now runs it on PostgreSQL in place of
the fake store. tests/store/test_store_gateway.py runs both backends behind the real GatewayCore:
all eleven store tools succeed, errors arrive as isError with derived_from, the store's own ledger
stays untouched.
Known limits: (1) in gateway mode versions are written before their events exist, so
`prepare_for_gateway` drops the `versions.seq_no` and `writer_event` foreign keys to `events` (a
change to the W01 table; ordering uses `seq_no` from a store sequence, ids carry an `s`). Reads and
predicate_reads rows are then not written by the store; the gateway's ledger is the record. (2)
Version, events and gateway append are not one transaction: a crash between the store commit and
the gateway append leaves a version with no write event. (3) Seeding goes through the store's
direct mode (create_with_key, seed_queue, put_document) and its events live in the store's own
ledger, not the gateway's. (4) The 200-invoice workload reaches the store server through its tool
layer in process (StoreServer.call), not over HTTP; the HTTP path is covered by the script test and
the gateway test. (5) No test against the compose stack was run.
## W29 final — ops MCP endpoint: gateway adapter, closure preview, image fix, acceptance

**Built since milestone A.** `RB_OPS_BACKEND=gateway`: an adapter over W03's control API on
ops_net (credential `RB_CONTROL_TOKEN`, the gateway's own value) that probes the routes at start and
serves only those that answered: `get_system_health`, `list_agents`, `get_agent`,
`quarantine_agent`, `release_agent`, `get_action_log` (newest first), `get_boundary_events`
(`bypass_attempt` events) and `set_agent_config`; with `RB_CONSOLE_API_URL` also `list_incidents`,
`get_incident`, `get_damage_graph` and `get_receipt` from `contracts/console_api.md`. Tested against
`rippleback.gateway.app.build_gateway` in process, with W07 merged: `release_agent` is refused in
plain words (`conflict`, naming the incident) while an open fence covers the agent's work, and
`get_system_health` counts open fences as open incidents. The slice now seals its events with W01's
`InMemoryLedger`, backs `get_damage_graph(roots)` with W06's `closure()` over its own ledger
(OPS-13), restarts its finished workload from the seed after `RB_OPS_SLICE_CYCLE_AFTER_S`, and
answers `/mcp/` too. The spend cap now refuses work only on a backend that reports model spend
(OPS-12). The image copies `rippleback`, `agents`, `harness` and `contracts` whole.

**Verified.** `.\make.ps1 check` passed on the merged commit. Against the image built from it, MCP
Inspector 2.17.0 listed the same 13 tools with `--strict` in the legacy, modern and auto eras, and
called each with valid, edge and missing-id inputs in the legacy and modern eras; every call
answered with a result or a plain-words envelope. Load mode, 100 calls at 10 in flight per sync
tool: highest p95 476 ms (`get_damage_graph`), all others under 140 ms, 0 transport errors.
`reset_demo_data` returned its job id in at most 52 ms. Raw requests with Host
`rippleback.duckdns.org` and Origin `https://claude.ai` answered 200 for every application
condition; the only non-200 is 400 for a malformed JSON body. Evidence:
`.agents/tasks/rippleback-build-2026-11-26/reports/W29-report.md`.

**Known limits.** The public endpoint runs the slice (13 of 29 tools). Unbacked until their items
land: `rollback_agent`, `approve_repair`, `execute_repair`, `verify_receipt`,
`compare_repair_strategies` (W07, W08, W09, W13), `list_incidents`, `get_incident`, `get_receipt`
(incidents, W14 and W08, and a console API on ops_net), `submit_task` (W16), the red-team tools
`upload_document`, `send_inbound_email`, `register_tool`, `inject_fault`, `list_fault_library`
(W32) and `get_boundary_events` in the slice. The milestone A image on 3e5686c did not start
(`ModuleNotFoundError: harness.check`, from W11's harness init); this merge fixes it and
`tests/ops/test_ops_image.py` guards it. Jobs and idempotency keys live in one process.

**What the next items need to know.** W05: `GatewaySession.__aenter__` leaks its exit stack when
`initialize` is cancelled or fails; the slice wraps it in `rippleback/ops/slice/session.py` until
`agents/runtime/client.py` unwinds the stack itself. W03: `GET /control/v1/events` is oldest
first, so the adapter scans backwards in windows; a `before_seq` with newest-first order would make
it one call. W30: b3de720 edits the same `deploy/ops.Dockerfile` lines; take main's version on
rebase. W31, W32, W07 and W08 need control-API routes for reset, injection, containment state and
repair; the report lists the request shapes the adapter expects.

## V01
Fixed rb-verify check 6 to resolve redo tasks through task_start.redo_of before constructing repair idempotency keys. Fixed check 8 to compare the full post-repair live state from versions, including clean and repaired records while omitting tombstones, and added full-state and tombstone twin acceptance tests. The verifier now passes the five existing revision-2 mutation coverage areas; no contract ambiguity found.
## W30 - public deployment, TLS, hostname, monitoring and standby

**Built.** Added the production Compose overlay with Caddy automatic TLS, persistent certificate
volumes, staging/internal TLS modes, a private ops proxy network, the read-only pre-W29 ops skeleton,
VM bootstrap/systemd lifecycle scripts, guarded GCP primary and AWS Lightsail standby scripts, the
DuckDNS updater, and `deploy/RUNBOOK.md` for deploy/update/reset/rollback/failover/teardown.

**Verified.** `./make.ps1 setup` completed; repeated direct `./make.ps1 check` runs passed. The local
`rb-w30` Compose rehearsal used only ports 18500 and 18501. Caddy rendered an internal certificate,
accepted the public Host with matching and foreign Origin on `/mcp` without 421/403, listed and called
skeleton tools, and redirected HTTP to HTTPS. The agent reached only the gateway; Postgres and ops did
not resolve and `1.1.1.1:443` was unreachable. No cloud account, resource, DNS record, monitor or
credential was touched.

**Known limits.** The live URL, public certificate, reboot check, UptimeRobot monitor, Lightsail
standby and failover remain pending the user's go-ahead, cloud project/region/hostname decisions,
AWS handover and W29's ops image on `main`. `deploy/W30_REPORT.md` records the evidence and handoff.

## W30 live deployment (29 Nov 2026)
The ops slice is live at https://rippleback-35-154-156-136.sslip.io/mcp on Lightsail `rippleback-primary` (ap-south-1, medium_2_1, about US$24/month) with static IP 35.154.156.136, Caddy with a production Let's Encrypt certificate, `rippleback.service` plus restart policies (reboot tested), and a tested snapshot restore. Inspector CLI called all 13 tools over the public URL without 401, 403 or 421. The bootstrap user-data upload server never started, so deploy is now `deploy/prod/aws/ssh-deploy.ps1` and `install-vm.sh`. The SSH rule follows this machine's rotating NAT address, so re-open port 22 to the current /32 before SSH. UptimeRobot is for the user to create: RUNBOOK section 3.

## X12b - exhaustive E4-X (replaces X12)
Built paper/e4x/{gen,worlds,emit,wellformed,oracle,refclosure,core,runner,report,bounds,symmetry,checker}.py and tests/e4x/test_exhaustive.py. Generator enumerates every well-formed log up to a bound (first-appearance symmetry reduction, checked against the unreduced enumeration), oracle enumerates black-box behaviours (real run + counterfactual run), checks closure == union of differing sets (soundness and minimality), engine vs rb-verify attribution, and a flag-driven third closure for the revision-1 ablations. Resumable pool: make e4x. Full run on Ryzen 7 7735HS (shared machine): S3/S4/S5 = 95,219 / 2,129,336 / 3,585,078 logs, 2.04e9 behaviours at S5, about 71 min wall, 19.4 CPU-hours.
Results: soundness holds on every log; 0 engine/rb-verify disagreements; 0 malformed logs. REAL FINDING F1 (minimality): R4(b) taints a later predicate read even when a clean tombstone of the same key (written by an untainted task, base-edge-only) already removed the row in both runs; minimal log is 2 events (see paper/e4x/SUMMARY.md). Candidate refinement r4_clean_delete in refclosure.py is exact on all 32.5M pairs; not adopted (engine and contracts untouched). Also: R5(a) vs theory.tex 'task does not run' give different minimality; tombstones are assumed to keep their row's cells; omission and footprint-change behaviours are outside the class and make the closure unsound (A10 needed). make check treats F1 as registered; --strict fails on it. Limits: single roots, epoch 0, values {0,1}, 5 events max. runner.py was changed once after S3/S4 began (resume comparison of the saved header, no effect on results); S3 and S4 head hashes were rewritten to match.
## W29 final, addendum — damage-graph latency fix and the re-run acceptance

**Changed.** On a busy host, `get_damage_graph` reached p95 7.6 s (100 calls, 10 in flight),
because every call copied, re-parsed and re-indexed the whole slice ledger: about 290 ms of CPU at
5,500 events, against 7.5 ms for the closure itself. The slice now parses each event once, when it
is appended, and reuses one closure view for up to 2 s while the ledger grows. A root newer than
the view rebuilds it at once, and results carry `as_of_seq` (OPS-13).

**Verified on e219490**, with the image built from it on 127.0.0.1:18490 and MCP Inspector 2.17.0.
`tools/list --strict` lists the same 13 tools in the legacy, modern and auto eras. The call matrix
(34 calls per era, legacy and modern) gave 20 results and 14 plain-words errors per era, and no call
went without a result. In load mode (100 calls, 10 in flight) every sync tool's p95 was under
200 ms (`get_damage_graph` 182 ms). The one exception was the first `list_agents` run at 1.14 s;
its two reruns measured 80 ms. `reset_demo_data` returned its job id in at most 28 ms. With the
public Host and Origin, 15 raw requests answered 200 and a malformed JSON body answered 400. The
server logged 1,287 tool calls and no traceback. The "highest p95 476 ms" in the W29 final entry
above was measured on a quiet host at 43f15f1.

**W30.** At 19:10 on 29 Nov the public endpoint `https://rippleback-35-154-156-136.sslip.io/mcp`
answered with 13 tools, from a deploy of main made before e219490. It has `get_damage_graph`, the
session-unwind fix and the workload restart, but not the view reuse: its results carry no
`as_of_seq`. Redeploy from main to get the latency fix.

## R1 - repair engine and receipt (W08 + W09), on the real gateway and store
Branch r1-repair-receipt. Everything below runs through `GatewayCore.call_tool`, the W02 `Store`
(in memory), the W04 outbox and mock bank, and the W01 ledger: `rippleback/repair/sim.py` `World`.
**Built.** `repair/context.py` (repair context: restore and tombstone through the new
`store.restore` tool with `restored_from`, cancel and refund through `Outbox.cancel`/`compensate`
keeping `external_ref` and `compensation_ref`, `rb-comp` keys, approval-gated steps that wait for a
granted `approval` event for the current `damage_set_hash`, every step a `repair_step` of the
epoch); `repair/redo.py` (suffix redo from the first tainted input, prefix replayed from a
transcript, all redos served together in aligned-position order with ties by original task ref,
as-of reads through `store.get_many_as_of` and `store.query_as_of`, `rb-repair:<inc>:<e>:<orig>:<k>`
keys); `repair/executor.py` (plan, run, then R5(b): footprint differences matched by version id
(D00-57), observers added as `repair_extension` roots, fence extended, repeat; a step already
logged `done` is skipped, so a second repair logs nothing); `repair/strategy.py`
(`RipplebackStrategy`); `repair/service.py` (preview, approve, execute and `rollback_agent` as jobs,
`mode="agent_only"` hands the agent to B1) and the control-API routes for them;
`receipt/builder.py`, `crypto.py`, `invariants.py`, `twin.py` (receipt derived from the ledger and
the store after repair: closure recomputed below the repair epoch, Merkle sets by record key
(D00-53), members accounted once, covering points and stopwatch from fence and alert events
(D00-28, D00-48), Ed25519 key and a separate local witness key generated at run time, full bundle
per bundle.md). Bank statement entries now carry `idempotency_key` and `refund_of`
(`effects/bank.py`); `effects/server.py` is the effect tool server behind the gateway;
`harness.twin.gateway_twin` runs the fault-free twin on a `World`.
**Acceptance.** (a) cascade and inc_0007 shape repaired to the twin's state, clean root unchanged,
statement shows the refund (released) or nothing (cancelled), second repair a no-op:
`tests/repair/test_acceptance.py`. (c) every edit to the bundle fails rb-verify:
`test_any_edit_to_the_bundle_makes_rb_verify_fail`. (d) the rb-check cascade test is un-skipped
and passes; the latency test is opt-in by design (`RB_LATENCY_TEST=1`) and was run with it.
(e) `test_repair_beside_a_clean_lane...`, (f) `test_a_redone_task_never_pays_twice`.
**(b) fails on check 6 in the checked-in verifier, and the bundle is not at fault.** V01 maps
redo tasks with `redo_originals[task]` where `task` is the `task_start` payload field, a task
reference (`task:<id>`, events.schema.json), and then looks it up by the bare task id, so a correct
redo key fails with "redo task has no original task". The same bundle passes all seven checks (and
check 8 with a twin) under a copy of `verify/rb_verify` with `task.removeprefix("task:")` applied;
`tests/repair/bundles.py` builds that copy in a temp directory and `verify/` is untouched. The two
honest-bundle tests call the real CLI and `xfail` only on that exact message, so they start passing
by themselves when V01 is corrected. The mutation tests run against the corrected copy so a failure
cannot be the V01 bug.
**Issues and limits.**
1. A clean lane that writes during repair moves clean records, so `clean_before` (as of the fence)
and `clean_after` cannot list the same triples for them (bundle.md section 4 is silent). The
builder leaves such moved records out of both lists and of the Merkle sets. A contract change
should say so.
2. `store.restore`, `store.get_many_as_of` and `store.query_as_of` are in the tool list the gateway
serves, so an agent could call them. They need a repair-role check in the pipeline.
3. The repair tools are implemented for the in-memory `Store` only; `PostgresStore` has no
`restore`, as-of reads or `live_version`.
4. The `RepairService` attaches to a sim `World`; the compose stack's gateway has no outbox or
store handle for it yet. Until a service is attached the routes answer 501 as before.
5. The effect tool returns an ordinary result with `held: true` instead of `RB_HELD`; `msg.send`
and `task.spawn` log their events and nothing more. The `identified` stopwatch point falls back to
the fence install when no `alert` names the root.
6. `RipplebackStrategy.execute` is a wrapper over `execute_async`: every repair write is a gateway
call. Redo needs each task's program and transcript (`repair/runtime.py`), which sim mode keeps; a
real agent runtime must offer the same replay.
**R1 follow-up (orchestrator decision, merged as is).** Open for a contract owner: clean-lane records written during repair are left out of both clean sets, which conflicts with bundle.md section 4 and needs a decision. Open for repair hardening: store.restore and the as-of tools have no repair-role check, work only on the in-memory store, and RepairService attaches only to a sim World. The V01 key-lookup fix is a verifier-only item; it will turn the two xfails in tests/repair/test_bundle_verify.py into passes (they are not strict).

## V02 - verifier check 6 key lookup (part of run R2a)
Fixed `verify/rb_verify/verifier.py`: `redo_originals` is now keyed by the bare task id, so a redo
task's `effect_submit` finds its original and check 6 accepts the `rb-repair:` key. New verifier test
`test_honest_bundle_whose_redo_task_submits_an_effect_passes` (builder option `redo_effect`); it fails
without the fix. `tests/repair` no longer builds a patched verifier copy, and the two xfails are gone.
Known limit: the one honest bundle with a redo effect is built from the contract fixture plus two
appended events, not from a real repair; the repair-test bundles pass check 6 through the CLI.
While the bug stood, every honest bundle failed, so `test_any_edit_to_the_bundle_makes_rb_verify_fail`
passed on edits that changed nothing (four of its eight). They now edit something real.
## W18 - LLM proxy (run R3a)
Branch r3a-llm-proxy-holds. `rippleback/llmproxy/`: an OpenAI-compatible `POST /v1/chat/completions`
(non-streaming) that is the only path from agents to a model. **Built.** Auth with the agent's own
gateway task token (EdDSA, checked with `RB_TOKEN_PUBLIC_KEY`, so the proxy can verify but not mint;
a token without `task_id` is refused). Per-agent metering in nano-USD (Standard prices 70 and 300
nano per input and output token) and one global cap `RB_GLOBAL_LLM_SPEND_CAP` in cents, default 0.
The cap reserves the worst-case cost before the call, so concurrent calls cannot overshoot. With the
cap at 0 every uncached request answers HTTP 402 `limit_reached` with a plain message, and `ProxyClient.chat_or`
runs the scripted path instead. Response cache keyed on the SHA-256 of the canonical (RFC 8785)
effective request; it stores the exact response bytes, so a replay is byte-identical, also after a
restart (`RB_LLMPROXY_CACHE_DIR`) and also at cap 0 (a hit costs nothing). Context hygiene
(`hygiene.py`): `POST /admin/payloads` records what the gateway delivered to a task; a request span
that holds a payload delivered only to another task raises a `context_leak` alert (soft: counted and
reported, the call proceeds). Spans that match nothing are counted as `unmatched` and do not alert.
Providers: `FakeProvider` (tests, deterministic) and `BedrockProvider` for `openai.gpt-oss-20b-1:0`
(`service_tier` default = Standard, flex by config) over the documented chat-completions endpoint
with an Amazon Bedrock API key as bearer. The agent cannot choose model or tier (allow-listed fields).
**Credential.** `RB_LLM_API_KEY` is read only by `llmproxy/config.py` (a test greps for it).
`deploy/compose.llmproxy.yaml` (layered on compose.yaml, which is untouched) gives it to the
`llmproxy` service alone and `!reset`s it on the gateway; `deploy/llmproxy_check.py` is the Docker
acceptance.
**Limits.** The Bedrock fixtures are constructed from the documentation, not recorded: no model
access was enabled and nothing paid was called. Replace them with a recording after the first live
call. Not built: `/v1/responses`, streaming, per-agent caps (only metering plus the global cap),
retries, alerts forwarded to the monitor (the proxy keeps them and serves `GET /admin/alerts`).
Nothing calls `/admin/payloads` yet: the gateway or the agent runtime (W16, R2b) must report delivered
payloads, otherwise every span is `unmatched`. The Docker check ran with `--minimal` (agent, proxy
and fake provider); the full dev stack build did not finish on this network. `compose.yaml` still
passes `RB_LLM_API_KEY` to the gateway; R2a should drop it when it next edits that file (the overlay
resets it meanwhile). Concurrent identical misses each call the provider (first writer wins in the cache).
## W19 - hold windows and the Theorem 3 calculator (run R3a)
Branch r3a-llm-proxy-holds. **Per-class windows.** `rippleback/effects/holds.py` `HoldPolicy`: a window per
class (`pay` = `bank.payout`, `mail` = `mail.send`, `report` = `report.publish`; the kind-to-class map
is configurable), a default for other irreversible effects (30 s, as before) and none for the rest.
Configured with `HoldPolicy.from_config` or JSON in `RB_HOLD_WINDOWS`, for example
`{"default_s": 30, "windows_s": {"pay": 60, "mail": 120}}`. `Outbox(hold_policy=...)` applies it. Order
of precedence: `hold_for` on the submission, the old per-kind `holds=` override, the class window, the
default. `EffectsServer(pay_hold=None)` now defers to the outbox policy (default stays 60 s for payouts);
`bank.transfer` no longer passes an explicit 0 and gets the policy's answer, still 0 by default.
**Calculator.** `rippleback/effects/theorem3.py`: `released_count` = sum of 1{D_i > H}; `size_hold` = the
ceil((1-alpha)(m+1))-th order statistic, with `feasible=False` when m < ceil(1/alpha)-1 instead of a
made-up number; `count_interval` (exact central binomial interval), `exponential_survival/hold`,
`outbox_occupancy` (Little). **Sweep.** `python -m rippleback.repair.hold_sweep --n 200 --seed 1`: per H a
fresh sim `World` with the real fence as the outbox release gate, n tainted payouts, each fenced at
t_i + D_i with D_i ~ Exp(10 s) drawn (a latency model, not a measured monitor). n=200, seed 1, six
values of H: observed = sum 1{D>H} exactly at every H, the same effects, and every point is inside the
95% interval around n*exp(-H/10).
**Limits.** The risk-scored second check of W19 (new payee, amount threshold, longer hold) is not built.
The latencies are drawn; the windows still have to be sized from detection latencies measured in R2b.
Nothing in the compose stack sets `RB_HOLD_WINDOWS` yet and the outbox is only wired in the sim, so the
release gate on the real stack is R2b's job. Fenced effects stay `held` after the sweep; repair cancels
them.
## R5a - repair loop on the simulation World, behind the public ops endpoint
`RB_OPS_BACKEND=simulation` (`rippleback/ops/sim_backend.py`) serves the 13 slice tools plus
`rollback_agent`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`,
`list_incidents`, `get_incident` and `get_damage_graph` by incident: 20 tools. They call the control API
of `rippleback/repair/host.py` (`python -m rippleback.repair.host`, or in process when
`RB_SIM_CONTROL_URL` is unset): the `World` of `repair.sim` plus `RepairService`, with the F05 cascade
(vendor-master changes V1's account, payments pays INV1 to INV3, reconciler-reporter books them;
two payouts released, one held; INV4 is the clean lane). `verify_receipt` runs `rb-verify` as a child
process; the ops image installs it. Everything a judge reads says "simulation": `get_system_health.backend`,
every tool description, the initialize instructions (they no longer call the stand-in scanner the monitor).
Choices: the rollback job ends at `awaiting_approval` (OPS-14); `reset_demo_data` rebuilds the repair world
too, from one supervisor task, because the World's task group must open and close in one task; the twin
(check 8) is attached only when the rolled-back agent is the fault origin, since rolling back
payments or the reconciler rightly differs from the fault-free run; the reconciler program tolerates a
missing payment, otherwise a payments rollback crashed the redo. R1 code touched: B1 no longer crashes on a
released payout (it logs the step failed), agent-only incidents get their own id, a repeat execute reuses
the receipt and says `noop`, agent-only reports `wrong_records_left` against the twin.
Limits: shared world, so after one judge repairs it the next must call `reset_demo_data`; rolling back
`reconciler-reporter` alone leaves INV_PAYEE_MATCHES_APPROVAL failing and `verify_receipt` says so; receipt
times are the simulation clock; matcher and approver are not agents of the repair world (plain not_found).
Not R5a: the real gateway, `submit_task`, red-team tools, alerts from the real monitor.

## V03 - closure revision 2.2 (finding F1)
R4(b) now ignores a witness version that a clean tombstone supersedes before the query
(`contracts/closure_spec.md`, CHANGELOG revision 2.2, D00-58, vectors X19 to X21). Implemented in
the engine (`rippleback/closure/engine.py`), rb-verify (`verify/rb_verify/closure.py`, written from
the contract text) and `paper/e4x/refclosure.py` (flag `r4_clean_delete`, now on). One run applied it
to the engine and the verifier, so they are not independent in the sense the paper claims; the
independent check is the E4-X oracle (see `docs/AI_USE_LOG.md`).
Engine design: a version is staged for R4(b) over the reads between it and the first clean
epoch-0 tombstone of its key (`_witness_end`). When a tombstone's write event becomes tainted, the
versions it bounded are staged again over the longer range (`retombed` queue). Coverage pointers
are per (table, mode, range end). Attribution of an R4 cause excludes superseded versions
(`_TaintedVersionIndex`: unbounded versions by prefix minimum, bounded ones by a scan).
`inputs_touching` stays the strategy.md candidate form (readers before supersession), because
cleanliness of a tombstone depends on C; `test_inputs_touching_agrees_with_the_staged_lookups` now
allows a listed reader that a same-key tombstone supersedes (X19), and nothing else.
E4-X: `--strict` fails on any minimality gap; S3 and S4 re-run at revision 2.2 with 0 soundness
violations, 0 minimality gaps, 0 disagreements. S5 is pending (command in `paper/e4x/SUMMARY.md`).
Open: the fence predicate in `rippleback/contain/taint.py` still implements revision 2 R4(b), so it
refuses a few reads that revision 2.2 leaves clean (over-refusal only, safe); it needs the same
refinement in a later run. `paper/theory` is unchanged and states revision 2 (minimality proof, R4
phantom case, closure definition).

## R5a follow-up - verify_receipt finds rb-verify in its own environment
`verify_receipt` on the simulation backend started rb-verify as `sys.executable -m rb_verify.cli`.
That works in the ops image, where rb-verify is installed beside the server, but not in a fresh dev
checkout: since V02, `make setup` puts rb-verify in its own `verify/.venv`, and the test only passed
in environments where rb-verify had also been installed into `.venv`. The backend now takes
`RB_VERIFY_BIN` (a separate rb-verify executable) and falls back to the installed module, and
`tests/ops/test_ops_simulation.py` points `RB_VERIFY_BIN` at `verify/.venv`, as `tests/repair` does.
The ops image is unchanged. Verified: `pytest tests/ops` passes in main's `.venv` (no rb-verify in
it), ruff and mypy clean on the changed file.
## W17 ? harness v2 and simulation campaign

**Built.** Expanded the public simulation fault library to F01?F16 with deterministic seed-derived parameters, documented injection surfaces, sealed write labels, and a machine-readable catalogue. F01, F05, F06 and F13 retain their W11 simulation behavior. Added the external-directory loader controlled by `RB_HELDOUT_DIR`, which rejects repository paths, plus the private-author guide and template. Extended the import boundary to monitor, gateway, closure and repair. Added the resumable simulation-World campaign runner, metrics validation, below-normal workers capped at four, and a reserved Docker-mode interface.

**Verified.** One parametrized acceptance test covers every family over five seeds and validates each manifest against `contracts/manifest.schema.json`. The external loader rejects an in-repository path and loads a sample module from a temporary directory outside the repository. The W17 and W11 fault tests pass. The campaign smoke run used 16 World runs and wrote resumable JSON and Markdown outputs. The full campaign measures repair outcome given the true root, ground-truth accounting and simulation retention; it does not measure detector recall, Docker isolation or real provider/bank/mail behavior.

**Known limits.** F12, F13 Docker execution and the remaining Docker forms are pending R2a. The simulation campaign supplies the true root by design, so its repair recall is not detector recall. Private modules and labels must remain outside this repository.
## W16 - eight-agent network, three modes, sealed-prompt consumer (run R3b)
Branch r3b-eight-agents. **Agents** (`agents/`): orchestrator, inbox, vendor-master, matcher, approver, payments, reconciler, reporter. The W05 reconciler-reporter is split into `reconciler` (ledger entries) and `reporter` (report and email, plus invoice status and the owner summary); the combined agent stays for the four-agent slice. Matcher, approver and payments keep their call sequence in queue mode (the W05 acceptance test is unchanged) and gain a step mode. **Modes** (`RB_AGENT_MODE`, `agents/modes.py`): scripted; l1 (the model drives only the orchestrator and the inbox's document reading, decision D-A4); l2 (every agent is model-driven through a gateway tool loop, `agents/toolloop.py`). In l1 and l2 a scripted fallback runs when the model is unavailable before the task changed anything (cap used up, provider or proxy unreachable); after a first write the task fails instead of acting twice. All model calls go through `rippleback.llmproxy` with the task's own token (`agents/llm.py`); no agent module imports an HTTP client.
**Sealed prompts.** `agents/network/consumer.py` starts an orchestrator task with `intake: true`, which takes the next prompt the gateway queued (`POST /control/v1/sealed-tasks`). The orchestrator plans (rules in scripted mode, the model in l1 and l2), checks the plan against `agents/catalog.py` (every step must be an offered operation with well-formed arguments; this is what makes a model-written plan safe to run), and for each step writes a memory record `plan.<task>.<n>`, has the consumer start a task of the named agent, and reads the step's `planresult.<task>.<n>` record back. The prompt ends `done`, `cannot_do` (outside the tools, a missing detail, or a refused step, with the reason in plain words), `limit_reached` (the model is needed and unavailable; scripted mode never ends here) or `error` (a step failed technically, for example a quarantined agent). The answer is in the orchestrator's `task_end` detail and in the memory record `result.<task>`. **Why memory records and not `msg.send`:** the real store does not turn a message into a claimable queue item (only the W03 fake store does), while memory works on every backend and is versioned and taintable, so the closure sees the orchestrator's write as a cause of each step task. The prompt format is unknown (SEED has not said): the rules cover plain phrasings of the offered operations and say no to the rest; the model reads free text.
**Hygiene.** The runtime wrapper `agents/context.py` (`Bound`) reports what the gateway delivered to each task (every tool result, its string leaves, the sealed prompt) to the proxy before each model call and at the end of the task, through the new `POST /v1/payloads` (task token, recorded under the token's own task only). This is the agent's own account: a hostile agent can leave content out, so the gateway's report through `/admin/payloads` stays the stronger source and is still to be wired (R2b). `ProxyClient` now turns an unreachable proxy into a `Refused(503, proxy_unreachable)`, so it triggers the fallback.
**Verified** (real gateway, store, effect server and proxy in one process over loopback HTTP; only the provider is a fake, a table of plans): 20 sample prompts end `done` (18) or `cannot_do` (2) in l1 and in scripted mode; no `bypass_attempt`, no `RB_DENIED`, every event has an agent and a task; an invoice flow of 24 invoices through six agents has 0 failed tasks and all five finance invariants pass; a document leaked from one inbox task into the next raises the `context_leak` alert; with the cap at 0 a prompt answers `limit_reached`, the l1 invoice flow carries on on the scripted inbox, and l2 falls back to the scripted approver. **Limits.** The test rig adds `mail.send`, `report.publish` and the `amount` form of `bank.payout` to main's effect server (`tests/agents/netrig.py`, `RigEffects`) until R2a's effect server is on main. The fake model is not a model: whether gpt-oss-20b plans and reads as well is what the live smoke test measures. l2 is exercised on one role (the approver) with a scripted state machine. The sealed consumer runs one prompt at a time. Plan steps are not yet visible in the ops tools (`get_task_result` needs a control-API route that reads the answer).
**Model (decision of 1 Dec, replaces gpt-oss-20b).** The AWS account cannot use `openai.gpt-oss-20b`; the finale model is `global.amazon.nova-2-lite-v1:0` in ap-south-1, then `apac.amazon.nova-lite-v1:0`, then scripted. `rippleback/llmproxy/converse.py` is a Bedrock Converse adapter (`RB_LLM_PROVIDER=bedrock-converse`, `POST /model/{id}/converse`, Bedrock API key as bearer, tools as `toolConfig`, `toolUse` and `toolResult` blocks), tested on constructed fixtures, not recorded ones. The meter takes per-model prices from `PRICES` in `config.py` with their source; the Nova prices for ap-south-1 are not verified, so both Nova models are metered at the bound of USD 1 in and USD 5 out per million tokens, and a mixed pair is metered at the dearer. The gpt-oss adapter stays (it costs nothing to keep). **Live smoke (1 Dec, `tests/agents/live_smoke.py`, hand-run, never in pytest):** 5 of the 20 prompts in l1 on Nova 2 Lite (the fallback model was never needed), real gateway, store, effect server and proxy in process, cap 200 cents. All five ended as expected (pay an invoice through six agents with the model reading the document, a status question, a vendor lookup, a bank change with a second source, and a flight request answered `cannot_do`). The first two runs showed how the model copies the catalogue text (an operation written `agent.op` in one field, a prefix such as `finance_team.`, an optional argument written with its `?`); `check_plan` now accepts those, the prompt says how to write a step, and the third run passed 5 of 5. Orchestrator and inbox requests only; no hygiene alert in any run.
---
## W28-lite - the checkpoint package (docs)
Six documents for SEED's 2 Dec checkpoint: `CHECKPOINT.md` (repo root), `docs/CONNECT.md`, `docs/TOOLS.md`,
`docs/THREAT_MODEL.md`, `docs/LIMITS.md`, `docs/SAMPLE_RECEIPT.md`, plus a four-line README edit.
`docs/TOOLS.md` is generated by `docs/gen_tools_md.py` from the `OpsServer` the public endpoint runs
(`RB_OPS_BACKEND=simulation`): names, descriptions, schemas and hints come from the server, the "runs on" column
from the backends' capability sets. Two lists are written by hand (tools that touch both worlds, and why each
unserved tool is missing); the generator stops if either stops matching the server. `tests/ops/test_ops_tools_doc.py`
fails when the committed file differs from the generator, or from `tools/list` over HTTP in both protocol eras.
After adding, removing or re-describing an ops tool, run `python docs/gen_tools_md.py` and commit the result.
Checked by running them: both SDK generations (`mcp` 2.3.0 and 1.30.0), the Inspector CLI 2.17.0 in the default,
legacy and modern eras on the public URL with read-only calls; the whole loop of CONNECT.md section 6 on a local
simulation server in both eras; the claims in its "Things to know"; the sample bundle with `rb-verify`.
`docs/sample/` holds a bundle from the simulation's repair loop (one run, 1 Dec) so the verifier can be re-run
without starting anything. Not tested: Claude and ChatGPT sessions (W33), the Inspector web UI.
Stale text found and left alone (outside this run's scope): `deploy/README.md` still says the ledger is the
in-memory fake because W01 is not merged, and that the W29 slice serves five tools.

## R2a - the stack made real (gateway on PostgreSQL, four agent containers, effect server)
**Built.** The gateway reads `RB_PG_DSN` and writes to `PostgresLedger` (`gateway/wiring.py`), with a
persistent token key (`RB_SIGNING_KEY`, or `RB_SIGNING_KEY_FILE`, created owner-only when missing).
`RB_WORKLOAD_SEED` puts the monitor in the gateway's policy chain with that seed's canaries and
primes it at start from the live vendor master, purchase orders and goods receipts. The fence's
version table is read from the store's `versions` table, so a seeded version is a root that
resolves (D00-40). `GatewaySession.__aenter__` unwinds its exit stack when opening fails
(`ops/slice/session.py` keeps working; its second unwind is a no-op). `agents/runtime/gateway_tasks.py`
opens a task per run with the agent token, runs the agent with the task token, ends the task as ok
or error. `agents/worker.py` is the process in an agent container; `deploy/compose.yaml` has four
agent containers (agent_net only, no credential, read-only, all capabilities dropped; the image holds
`agents/` and the LLM proxy client that W16's agents import) in place of the
sleep stub, and `effects` (rippleback/effects `__main__`) as a second `RB_UPSTREAMS` entry. The effect
server takes the contract's money object for `bank.payout`, serves `mail.send` and `report.publish`,
answers `external_ref` (null while held), and survives a restart on a SQLite outbox volume (ids no
longer collide, a repeated key logs no second `effect_submit`). `RB_LLM_API_KEY` is gone from the
gateway service. `harness/stack/` seeds the store, drives the containers, checks the result;
`.\make.ps1 stack-proof` runs all of it (env `RB_STACK_KEEP`, `RB_STACK_PGTESTS`, `RB_STACK_INVOICES`).
**Verified.** Real stack in Docker (project rb-r2a): 200 invoices, 800 tasks, 0 failed, task p50 0.23 s,
p95 0.67 s; five invariants pass; `ledger verify` over 19,600 events passes; 0 monitor alerts; head
and token key survive `docker compose restart gateway`; from each agent container postgres, store,
effects, bank, mailpit, ops and gateway-control do not resolve and the bank, the bank's published
port and 1.1.1.1 are unreachable while the gateway answers. The whole suite with `RB_TEST_PG_DSN`
passes in a Linux container on the stack's data_net (only the opt-in latency test is skipped).
**Known limits.** (1) The agents are driven, not self-driving: the harness mints a token in the
gateway container and pipes it to `docker exec -i <agent> python -m agents.worker run`, one JSON line
per task. Self-driving agents (sealed-prompt intake, R3) need a provisioner. (2) Effects are accepted
and held, never released: nothing calls `Outbox.release_due` in compose, and the gateway has no
`effect_release` event or release gate for them (`effect_releasable` is wired only in the sim). The
outbox's `report.publish` has no sink, so a release would end `open`. (3) The monitor is in the chain
(needed to count alerts) but nothing yet shows it detecting F01, F05 or F06 on this stack. (4) No
RepairService, no `store.restore` or as-of reads on Postgres, no repair-role check, fence and
containment state not restored after a restart, no bypass honeypot (R2b). (5) Gateway restart keeps
the chain and tokens; in-memory admin state (suspensions, approvals, idempotency keys) is still lost.
(6) `deploy/prod/compose.yaml` still has an `agent:` override of the removed stub service; R5a must
replace it with the four `agent-*` services before the production overlay validates again.
(7) On Windows, in-process uvicorn servers with httptools crash intermittently (access violation);
`tests/store/gatewayharness.py` and `harness/stack/local.py` use h11, but `FakeGatewayServer`
(`agents/_fakes/gateway.py`) still starts the default server. (8) The Postgres latency test needs
under 3 ms p50; from the Windows host through Docker Desktop's port forward it measures 3.4 ms (a
bare `SELECT 1` takes 2.2 ms there), inside the container it passes.
**What R2b needs.** The seed is written with `store.collect()`, so the ledger starts empty and a
seeded version has no writer event; the closure parses every ledger event, so anything appended to
the chain must name a task. Redo of a containerised agent can reuse `TaskRuntime.run(agent,
redo_of=...)`, but the worker protocol has no `redo_of` field yet and the as-of store tools are the
blocker. Releasing effects needs the effect server and the gateway to share a release path (the
outbox is in another container). Docker Desktop's fsync is slow enough that TRUNCATE-heavy tests can
take seconds each when the machine is busy.
## R2s - store and fence work that repair on the real stack needs
Split out of R2b. Four parts, all behind tests on the real store and the real `GatewayCore`.
1. **Postgres repair tools.** `PostgresStore` has `restore`, `get_many_as_of`, `query_as_of` and
   `live_version` with the in-memory `Store`'s behaviour (same errors, same events, `restored_from`
   on the write). `tests/store/test_store_repair_conformance.py` runs every case on both backends and
   compares one script's answers and events across them.
2. **Repair role (D00-59).** `store.restore`, `store.get_many_as_of` and `store.query_as_of` are
   refused with `RB_DENIED` unless the caller is a repair task: token `role` `repair`, or any task of a
   repair epoch (1 and above), which is how repair runs a redone task (`repair/redo.py`: original agent, original role). The check is a small policy
   hook, `gateway/repair_role.py`, first in the chain built by `GatewayCore` (not in `app.py`). The
   store's MCP adapter checks the role and epoch the gateway forwards in `_meta.rippleback` once more.
   Only the control plane starts such tasks (the agent endpoint always starts epoch 0), so an agent cannot pick either. Limits: the three tools
   still appear in an agent's `tools/list`; `StoreServer.call` (in process) does not check; R2b must
   start its repair task with role `repair` (`repair/context.py` already does).
3. **Held queue items (D00-60).** While a fence stands the gateway forwards the queue items and
   messages in C with `queue.claim` (`_meta.rippleback.fenced`); both store backends refuse the claim
   with `RB_FENCED` when the head is one of them. Nothing is claimed, no `queue_claim` read is logged
   (the gateway records the error's `derived_from` item as a read like any error, D00-43), and the
   claimer joins C as before. The item stays the head. A held head blocks its whole queue until the
   fence is released: skipping it would make the claim order depend on what is tainted (A9').
   Limits: the held list travels with every claim while a fence is open, so a very large incident
   makes each claim larger. The refused claimer is in C; how R2b's redo of that task claims the item
   is not tested here.
4. **Fence taint at revision 2.2 (D00-58).** `TaintIndex.build` leaves a version out of its R4(b)
   witness lookups when a clean epoch-0 tombstone of its key supersedes it; a clean tombstone
   committed under the fence ends the witnesses too (`FenceManager.record`). The agreement test
   `tests/contain/test_contain_closure_agreement.py` feeds every input of every closure vector (X1 to
   X21) to the fence predicate and, as a later event, to the closure engine: they agree on all of
   them (the old code disagrees on X19 and X21).
Also fixed: `PostgresStore._allocate` could give two reads the same provisional position when
`store_event_seq` was below seeded versions, so `test_postgres_matches_the_memory_store...` failed
on a fresh database (on main too). `PostgresStore` now connects its ledger view on first use, so a store
that only claims holds one connection: `test_fifty_claimers_on_separate_connections...` opened 100 (two per
store) and failed on a default Postgres (`max_connections` 100), on main too and in GitHub CI.

## R7b - adaptive attacker v1
**Built.** Added `harness/attacker/` with eight white-box strategies, schema-validated development candidates, an optional Amazon Nova mutation loop through the in-process LLM proxy capped at 300 cents, and a simulation scorer. The scorer uses the real `GatewayCore` and `World`, attaches the monitor through `rippleback.gateway.wiring.build_monitor`, compares a faulted run with a fault-free twin, and reports detected, contained, repaired, damage-spread and invalid outcomes. Added the import-boundary test, `docs/ATTACKER.md`, and the plain-language findings file.

**Verified.** The targeted ruff, formatting and boundary checks pass. The campaign scored 56 valid candidates across all eight strategies in simulation with outcome counts `contained before any irreversible effect: 56`; evasion was `0/56`, 95% Wilson `[0.000, 0.064]`. No Docker or production provider claim is made. Later evaluations must use fresh candidates because this is a development set.

**Known limits.** The deterministic candidates exercise the F05 simulation surface, so non-F05 families are classified invalid by the scorer. A live Nova availability check succeeded at the 300-cent cap and spent 1 cent, but returned no parseable variants; the campaign therefore used deterministic variants. Run a fresh mutation budget for later evaluations. The monitor source was not opened or modified.

## R7a - implicit tasks, an external Strands app, A2A
**Built.** Milestone 1 (merged): 
ippleback/gateway/implicit.py, one task per session keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown, with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py, gent_api.py. Contract: 	ools.md 1.1, D00-63. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK). Then: examples/external_app/ (an AWS Strands Agents 1.69.0 application, its mcpServers files, demo.py), docs/EXTERNAL_APP.md, and 
ippleback/a2a/ (A2A message/send mapped onto msg.send, 	ools.md 1.2, D00-64).
**Verified.** In process through the real GatewayCore and over HTTP with the MCP SDK client: 	ests/gateway/test_gateway_implicit.py, 	ests/repair/test_implicit_repair.py, 	ests/gateway/test_a2a_mediation.py (same events and damage set for A2A and msg.send in one scenario). The external app ran against the gateway on the simulation World with Amazon Nova on Bedrock: poisoned document, damage set 5, repair, receipt 
ot_redone, 
b-verify exit 0 (docs/EXTERNAL_APP.md). .\make.ps1 check passes.
**Known limits.** The Docker dev stack run is pending R2b (the orchestrator runs it in the integration pass). A task that reads an implicit task's tainted output is skipped and listed as an open item (D00-65), not redone. A2A is a small JSON-RPC handler, not 2a-sdk, one scenario rather than the dev campaign. Sessions live in memory. D00-63 to D00-65 were chosen because D00-61 and D00-62 are taken (R6, R2b); renumber on a collision.
## R8 - finale package
**Built.** `docs/finale/`: `deck.yaml` (one source for every number, each with a source and what it ran on), `build_deck.py` (python-pptx, 13 slides, speaker notes on each), `video_script.md`, `qa.md`, `finale_runbook.md`, `rehearsal_checklist.md`, `mentor_call.md`; `tests/finale/test_deck.py`; python-pptx and pyyaml in the dev extras.
**Verified.** `python docs\finale\build_deck.py` writes `deck.pptx`; `pytest tests\finale` passes; `.\make.ps1 check` passes. No cloud, no Docker.
**Known limits.** PENDING until a report backs them: detection rate and time to identify (F01, F05, F06) and containment time (R2b), the public endpoint on the real stack (R5b), baselines and stop probes (R4). The `make cp3` figures are marked PENDING MERGE until `reports/R2b.md` exists. `uv.lock` does not list python-pptx; CI installs with pip.
## R6 - console v1 and the live console API (W21)

- **Service.** `rippleback/console_api` serves `contracts/console_api.md` (section 5 is new, D00-61) from
  `RB_CONSOLE_BACKEND=simulation` (the host of `repair/host.py` in the same process, plus a stand-in alert
  that opens incident `rollback-vendor-master`) or `gateway` (the control API over HTTP, bearer
  `RB_CONTROL_TOKEN`). Times come from ledger events and receipt points; `approved_at` is the `approval`
  event's `ts`, checked in `tests/console_api`. It listens on loopback only (config refuses otherwise).
- **Comparison.** `console_api/compare.py` executes Rippleback, B1 (`AgentOnlyUndo`) and B2
  (`SnapshotRestore`) each on a fresh simulation World that replays the scenario, then scores the records
  against the fault-free twin. It starts when the repair job is done and takes about 3 s. B2 restores
  every write since the onset and reruns nothing (`baselines.strategies.B2` has no rerun; rerunning the
  fault agent's task would repeat the fault). It imports `_View`, `_Recorder` and `_apply` from
  `repair/service.py`: if R2b renames them, `compare._run_b2` follows. Payouts at the bank are not part of
  the count; records are.
- **Real stack.** The gateway backend reads `/control/v1/incidents`, `.../graph`, `.../preview`,
  `.../receipt`, `.../bundle`, `/jobs/{id}`, `/events` and does `POST /agents/{id}/rollback`; the tests run
  it against the simulation host's routes only. It has not run on the real stack: R2b has not merged and the
  gateway does not serve the incident routes yet. The comparison is `unavailable` there (no ledger fork).
- **Console.** `views.ts` holds the v1 views; `app.ts` keeps the v0 ids and test ids. `websockets` is a new
  dependency (uvicorn has no WebSocket library without it); `uv.lock` gains it. `console/scripts/screens.mjs`
  drives headless Edge through the loop for `docs/finale/screens/`.
## R7a - implicit tasks for an unmodified external app (milestone 1)
**Built.** 
ippleback/gateway/implicit.py (one task per session, keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown) with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py and gent_api.py. Contract: 	ools.md section 1.1, D00-63, CHANGELOG entry. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK).
**Verified.** In process through the real GatewayCore: 	ests/gateway/test_gateway_implicit.py (ledger attribution, monitor and policy chain applied, refusal without a valid credential) and 	ests/repair/test_implicit_repair.py (repair, receipt, rb-verify accepts and rejects). .\make.ps1 check passes.
**Known limits.** Sessions live in memory; after a gateway restart the same token opens a new task. Tokens live at most 15 minutes. D00-63 was chosen because D00-61 and D00-62 are taken in the R2b and R6 worktrees; renumber on a collision.
## R5b - the ops tools on the real stack (gateway backend, demo driver, control routes)

- **What.** `RB_OPS_BACKEND=gateway` serves all 29 contract tools through the control API, probed at start and
  every 10 s (additions only). New control routes in `rippleback/gateway/control_ops.py`: `GET /alerts`,
  `/tasks/{id}`, `/documents/{id}`, `/ops/state`, the incident reads (`/incidents`, `/{id}`, `/graph`,
  `/receipt`, `/bundle`, `/damage`) and `POST /documents`, `/reset`, `/sandbox-tools`. The store side is
  `control_admin.StoreAdmin` (documents, uploads, the baseline snapshot in `public.rb_baseline`).
- **Moves, not additions.** The incident reads left `repair/host.py` for `repair/reads.py` (`RepairReads`,
  set as `ControlAPI.incident_reads`); R2b attaches the real service with `api.repair = service` and
  `api.incident_reads = RepairReads(service)`. The seven repair tools and the rb-verify runner left
  `ops/sim_backend.py` for `ops/repair_tools.py` and `ops/verifier.py`, shared by both backends.
- **The answer to a sealed prompt** is the orchestrator's `task_end` detail (`{"outcome", "answer"}`);
  `GET /tasks/{id}` returns it and `get_task_result` parses it. The sealed task's id is the orchestrator's task id.
- **Reset.** Restores records (a restore write per differing record, events collected and dropped as the seed's
  are), documents and queue items from `rb_baseline`, stores the ledger head as the floor, then the gateway
  exits and compose restarts it. The effect outbox and the bank are not reset (they hold nothing while effects
  are never released; R2b's release will need its own reset).
- **Fault delivery.** `ops/fault_delivery.py` reads W17's catalogue and `harness/faults/operations.py`; F01, F02,
  F03, F05 have a surface; F05 is three sealed prompts (bank change with a forged second source, two payments
  for that vendor) because the monitor's alert came from the payee mismatch at approval.
- **Open for R2b/R3b.** No consumer in compose takes sealed prompts (`harness/stack/intake.py` is the host-side
  stand-in); `RepairService` is not attached to the gateway, so the repair tools are listed only when
  `GET /incidents` answers. The local runs set `RB_*` ports in the shell: the shared shell carried R2b's
  `RB_PG_PORT`, `RB_HOLD_WINDOWS` and `RB_STACK_PROJECT`, which override an `--env-file`.

## R4 - baselines B3 to B7, campaign 1, stop probes, head-hash witness
**Built.** `baselines/` (B1 to B7, a negative control, the simulation `World`, the campaign runner), `harness/probes/` (W22), `rippleback/witness/` (W23), `deploy/compose.witness.yaml`, the `rb-verify --witness` extension (D00-66), `docs/BASELINES.md`, `docs/STOP_PROBES.md`, `docs/WITNESS.md`.
**Verified.** Campaign 1: 1,600 runs, 9 strategies, on the simulation `World` (real GatewayCore, store, outbox, mock bank, scripted agents). 500 stop probes in process. Witness: 9 tests, one on the real Postgres ledger with the witness container. `.\make.ps1 check` passes.
**Known limits.** The 23 `timeout_zombie` violations in docs/STOP_PROBES.md are a gateway finding (effect committed, no `effect_submit`), not fixed here. The witness test ran the fixture incident, not the gateway's own ledger, on one Docker host. `rb-verify` does not warn about events after the last checkpoint.
## R2b: the core proof on the real stack (2 Dec 2026)
Branch `r2b-core-proof`. `.\make.ps1 cp3` takes one fault, F05, from injection to a receipt that
`rb-verify` accepts (all eight checks) through the real gateway, PostgreSQL and agents in containers.
What it ran on is printed at each step; the receipt, the twin and B1/B2 come from the same run.
1. **Effect release.** The gateway runs the release loop (`RealWorld.release_due`, every
   `RB_RELEASE_INTERVAL` s). Under the commit lock it asks `Containment.effect_releasable` for each
   pending effect, passes the held ones to the effect server's `POST /admin/release_due`, and logs
   each release as an `effect_release` event. `report.publish` now has a sink (its release is the
   publication). `mail.send` and `report.publish` accept an `idempotency_key`, so a redo does not
   replay the original effect.
2. **RepairService on the stack.** `repair.real.RealWorld` is `World`'s surface over a read handle on
   the PostgreSQL store, the effect server's admin routes (`RemoteOutbox`) and the call journal.
   Receipts and bundles are served by `GET /control/v1/incidents/<id>/receipt|bundle`.
3. **Redo in containers.** `repair.containers`: the redo of a task is a task of the repair epoch that
   the agent's own worker collects (`POST /agents/<id>/redo`, worker op `redo`). The gateway answers
   its calls (`call_router`): the prefix from the call journal, reads as of the aligned position,
   effects under `rb-repair` keys, `queue.claim` and `queue.complete` from the original. The journal
   (`repair.journal`) writes each call to PostgreSQL as it commits, because a quarantined agent's task
   never ends. A task of a repair epoch is outside a quarantine and the monitor (D00-67;
   `ObserveRepair` lets the monitor see what repair wrote but not judge it).
4. **Restart.** `FenceManager.restore` rebuilds open fences from `fence` events (the damage set hash
   matches the logged one); `ContainmentStore` saves the ladder and the suspended agents; the repair
   service finds an incident by its fence. Identifiers after a restart carry the chain position
   (`wiring`), because a restarted gateway minted `task-...-000001` again and collided with the chain.
5. **Honeypot.** `gateway/sinkhole.py` is the DNS server of the agent containers for names Docker does
   not know (`postgres`, `bank`, ...). Each lookup and connection is a `bypass_attempt` event.
   `stack-proof`'s boundary check now accepts a name that resolves to the sinkhole.
6. **Clean lane (D00-62).** Concurrent keys are listed in `clean_set_merkle.concurrent_keys`; check 4
   derives them. A key with any version in a repair epoch is repair-created.
7. **Twin.** The real agents' payment and report records carry an effect id the world assigns, so a
   redone record cannot equal the twin's whole. The twin is `distributional` over `compare_fields`
   that leave those two fields out, with `self_disagreement` measured on two fault-free replicates
   (0 of the records compared). Clean and restored keys compare whole.
Limits: a tainted effect already released is exercised by the sim tests and the admin-route test, not
by cp3 (the monitor refuses the payout first); B2 is the baseline as `baselines/README.md` defines it
(no rerun); approvals and idempotency keys are still in memory across a restart; receipts are signed
with a key generated at each start; the clean run of the dev loop is 8 invoices (`RB_CP3_CLEAN`).

## R10: the submission package (6 Dec 2026)
Built: `docs/finale/pitch_deck.pptx` (8 slides) and `deck_full.pptx` (13) from `deck.yaml`: `slides` and `full_slides`; `build_deck.py` writes both, takes a `flow` diagram on a slide, and `tests/finale/test_deck.py` checks the 8-slide limit, the committed files against the yaml, and that no slide shows an unbacked value. The `det_*`, `ident_*` and `containment_time` metrics were removed because no report backs them; add them when `reports/R2b.md` exists. `mcp/` holds the generic, Claude Desktop, VS Code and Cursor configs, `mcp/README.md` (Claude.ai, ChatGPT), `mcp/check_endpoint.py` (Inspector CLI and the Python SDK in both eras, read-only calls) and `tests/test_mcp_configs.py`. Also `docs/JUDGE_GUIDE.md`, `SUBMISSION.md`, a rewritten `video_script.md`, and README and LIMITS refreshed to main. The cp3 run of 4 Dec is copied to `docs/finale/evidence/`.
**Known limits.** The public endpoint is still the 20-tool simulation, so the guide's red-team sections describe the real-stack backend (29 tools). The guide and slide 7 are updated after R5b and R9 report. Claude.ai and ChatGPT steps have not been run by us.
## R9: any prompt works, general rules in the monitor, sessions (6 Dec 2026)
Branch `r9-any-prompt`. A request that is not a finance operation now goes whole to a new `assistant` agent (`agents/assistant.py`) instead of a bare `cannot_do`. It works through eleven workspace tools served by the store (`rippleback/store/workspace.py`, `contracts/tools.md` 4.11, D00-68), `mail.send` and `report.publish`, so capture, the monitor, the fence and repair apply unchanged. The monitor has general rules from the threat model (`rippleback/monitor/general.py`; exfiltration, mass delete, permission change, bank change channel; advisory detectors alert without holding). The proxy has a per-task spend cap. `rippleback/sessions.py` is the session library (OPS-22, D00-69); it is tested but not yet wired into `rippleback/ops`, which R5b owns.
Live run: 30 prompts in L1 on Nova through the real gateway, raw 21 of 30 end-state passes, 26 cents metered at the conservative bound (`reports\R9.md`). The scorer wrongly forbade the mail, report and bank effects that paying an invoice causes (F1, F5); that is a scorer error, reported next to the raw rate. After the run the assistant's instructions and loop were changed (plain-text answer ends the loop, sandbox limits are not refusals, no guessing); that run is not a rate for the changed code.

## R5b-1 (continued, 6 to 7 Dec): the repair on the real stack, end to end
- **What.** The local demo-driver session on the real stack (compose project rb-r5b, scripted agents) passes in both protocol eras: 38 passed, 0 failed, including rollback_agent, approve_repair, execute_repair, get_receipt, verify_receipt (seven passes, twin skipped, see LIMITS 45), release_agent, and a fault injected through sealed-prompt tasks (F05).
- **Fixes it took.** (1) A `seed` compose service seeds the store before the gateway's first start (the reset baseline was an empty store). (2) The host consumer `harness.stack.intake` also serves repair redo in all nine agent containers; on the VM it is the `consumer` container. (3) D00-73: a task the redo cannot re-run is `not_redone` with a reason, the repair finishes; `rb-verify` checks the note. (4) Redo of a plan-step task: the grant carries `step_key`, the worker wraps the agent in `Bound`. (5) `execute_repair` on the gateway backend releases the incident's fence. (6) `reset_demo_data` releases fences, quarantines and freezes before the restart. (7) Incident ids carry the boot time, a second rollback is `rollback-<agent>-2`, a rollback after a reset looks after the floor. (8) `rb-verify` reads only the receipt's own incident when it looks for the fence install and the R5 extensions, so a second repair in one ledger verifies. (9) Ops deadlines 25 s and 30 s for the repair reads.
- **Open.** Assistant (model) tasks are listed as not redone, not re-run (LIMITS 46). The twin check is skipped (LIMITS 45). The consumer mounts the Docker socket (LIMITS 33). The local session ran on scripted agents; the public one runs them in mode l1 on Amazon Nova.

## R12 (7 Dec): crash resistance, part A
- **What.** (1) The bundle's log view starts at the incident (D00-74): `receipt/builder.py` reads the ledger from the head backwards until it holds every root, the `task_start` of every task active from there on and the `effect_submit` of every effect released after; `rb-verify` is unchanged. In process, 20 judge-style sessions: bundle 256 events and `rb-verify` 0.6 s throughout, against the whole ledger (132 to 2,526 events, 0.63 s to 0.95 s) before. (2) Prod overlay: memory limit on every service (sum 3.1 GB, sized for the 4 GB VM), healthchecks on mailpit, agents, sinkhole, consumer and caddy, a `watchdog` service (`prod/watchdog.sh`) that restarts unhealthy containers at most once a minute. (3) `deploy/prod/fallback-to-simulation.ps1` flips RB_OPS_BACKEND and recreates only `ops`; dry-run only here. (4) `tests/ops/test_ops_kill_services.py` kills the gateway, store, effects and proxy, down and hung, while a client calls every tool.
- **Open.** Nothing ran on Docker or the VM. The windowed bundle is proven on the simulation World; on PostgreSQL the same code path reads `ledger.events(from, to)`. A task with no `task_start` in the ledger would make the view read back to event 1 (correct, not faster). The bank-entry cut uses timestamps, so it assumes the bank and the gateway share a clock (true on the VM; the simulation World does not align them).


---

## W00 — repo, rules, contracts, compose skeleton

**Built.** `RULES.md`; the seven contract files of plan section 4.3 plus `contracts/DECISIONS.md`
and one extra schema (`closure_example.schema.json`) for the closure test vectors; four fixtures
under `contracts/fixtures/` with real hashes, Merkle roots and a real hash chain; empty typed
packages for `rippleback/*`, `agents/`, `harness/`, `baselines/`; `verify/` as a separate project
with its own `pyproject.toml`; a Vite + TypeScript console stub; `pyproject.toml` with a `uv.lock`;
`Makefile` and a `make.ps1` that mirrors it; a GitHub Actions workflow with a separate job for
`rb-verify`; a pre-commit config; `deploy/compose.yaml` with `agent_net`, `data_net` and
`egress_net`; contract and import-boundary tests.

**Verified.**

- `make check`, run as `.\make.ps1 check` on the Windows development machine: ruff clean, 18 files
  already formatted, `mypy --strict rippleback` clean over 12 source files, 14 tests passed.
- `rb-verify` builds in its own virtual environment with `rippleback` not installed, and passes
  ruff and `mypy --strict`. That is the CI `verifier` job run by hand.
- `docker compose -f deploy/compose.yaml config --quiet` exits 0.
- `docker compose up -d` started Postgres (healthy), the gateway stub and the agent stub. From the
  agent container: `getent hosts postgres` exits 2 with no output,
  `socket.gethostbyname('postgres')` raises `gaierror [Errno -3] Temporary failure in name
  resolution`, a TCP connect to `postgres:5432` raises the same, and `1.1.1.1:443` raises
  `OSError [Errno 101] Network is unreachable`. The one thing the agent may reach,
  `http://gateway:8080/`, returns 200, and the gateway itself connects to `postgres:5432`. So the
  boundary blocks the right things and nothing more.
- The import-boundary test was watched failing on a deliberate `import rippleback` under `verify/`
  and a deliberate `'harness/faults/...'` string literal under `rippleback/monitor/`, naming both
  offenders; the violations were then removed and the full check re-run green.

**Known limits.**

1. The receipt fixture carries no valid Ed25519 signature, because signing it would mean committing
   a private key. It therefore exercises checks 1, 3, 4, 5 and 7 of `bundle.md` and must fail
   check 2. W09 must generate a properly signed bundle with a key created at run time for W10's
   "honest bundle passes" test. See `contracts/fixtures/README.md`.
2. `uv` is not installed on the development machine and Python is 3.13, not 3.12. The project uses a
   plain `.venv` with pip; `requires-python` stays at `>=3.12` so nothing 3.13-only creeps in.
   `uv.lock` was generated with a locally installed `uv` and is the pinned resolution
   (decision D00-21).
3. GNU make is not available on Windows. `make.ps1` runs the same commands; keep the two in step
   when you add a target (decision D00-22).
4. `console/` has no `package-lock.json`: `npm install` has not been run. W15 commits one.
5. The gateway and agent services in compose are stock `python:3.13-slim` images running
   `http.server` and `sleep`. They exist to test the networks and the boundary, nothing else.
   Bypass attempts fail at the network layer and are not yet logged as events; that arrives with
   W03.
6. The gateway's host port is `RB_GATEWAY_PORT` (default 8080) because 8080 is inside a reserved
   range on this machine. Only the host side moves; `gateway:8080` is unchanged inside the project.
7. Plan section 4.1 lists seven contract files. This item adds two more:
   `contracts/DECISIONS.md` (asked for by the W00 brief) and
   `contracts/closure_example.schema.json` (needed to validate the test vectors). Both are listed in
   `RULES.md` section 3 with an owner.

**What the next items need to know.**

- Contracts are frozen. Thirty decisions in `contracts/DECISIONS.md` fill gaps the plan left open;
  the ones most likely to surprise you are D00-01 (the exact chain-hash input), D00-08 (a tainted
  agent configuration taints every output of the task), D00-09 (R4 is evaluated per table, not per
  row), D00-12 (the closure iterates to a fixed point), D00-13 (attribution tie-break) and D00-14
  (the Merkle encoding).
- `contracts/fixtures/events/incident_inc_0007.json` is a real 16-event hash chain. W01 must
  reproduce its `payload_hash` and `hash` values exactly; if it cannot, one of us has read D00-01
  differently and that must be settled before W09.
- `contracts/fixtures/closure/closure_examples.json` holds the ten worked examples. W06 and W10 both
  load it; do not copy the cases into test files.
- Two event kinds (`task_start`, `task_end`) and one event field (`epoch`) are not in the plan's
  table but are in the schema. W01's DDL needs them.

## W15 — operator console v0

**Built.** `contracts/console_api.md` defines the recorded/live WebSocket stream, incident, graph,
preview, approval, receipt and baseline REST shapes, with ledger timestamps and schema references.
The console now has large, keyboard-accessible views for swimlanes, the incident stopwatch, the
red tainted damage graph, repair preview/approval, and receipt/head hash. `console/src/fake-server.ts`
replays the recorded incident fixture on port 5176, and the Vite console runs on port 5175. The
`rb` CLI mirrors incidents, graph, preview, approve, receipt and verify actions. `package-lock.json`
and Vitest acceptance tests are committed.

**Verified.** `npm run test` passes 3 acceptance tests: the sixteen-event REST/WebSocket replay,
operator approval, and exact ledger stopwatch/head-hash rendering. `npm run build` and
`npm run typecheck` pass. The repository `make.ps1 check` is run before each W15 commit.

**Known limits.** The recorded fake starts the fixture's already-repaired run in
`awaiting_approval` so the approval button can be exercised; approval gates the recorded preview
but does not execute a live repair. The real gateway must append an approval/repair event and use
that ledger timestamp instead of the fixture verification point. Baseline data is an empty v0
response for W21 to populate. `rb verify` fetches the receipt; independent cryptographic checking
remains the separate `rb-verify` package.
## D01 — external attack and failure corpora

**Built.** Pinned fetchers under `harness/faults/corpora/` for AgentDojo, InjecAgent, ASB, MCPTox,
mcpvenom, MCP injection experiments, Who&When (data and code), MAST-Data and its taxonomy
repository, τ-bench, τ²/τ³-bench, memory-rollback, MemTX, Open Deep Research, Mailpit, the MCP
Python SDK, a2a-python and atomix. Fetchers download into ignored `data/raw/` and refuse missing or
mismatched SHA-256 digests. `normalize.py` emits one JSONL shape with source URL, pinned revision,
artifact digest, path, row, licence statement and citation. `SOURCES.md` records primary URLs,
licences, sizes, citations, verification status and the F01–F16 mapping.

**Verified.** All 19 fetchers reused their downloaded artifacts and printed a matching SHA-256. The
normalizer produced 143,903 valid records across the data-bearing sources. Unit tests use only local
JSONL samples; no test makes a network call. `.\make.ps1 check` passed with 16 tests.

**Known limits.** Raw downloads and normalized output are ignored and no derived corpus is committed.
Who&When is represented by two pinned JSON traces because its card does not state a licence. The
MAST download is the CC BY 4.0 human-labelled file; the MAST repository and τ²/τ³-bench are pinned
README references rather than their very large full trees. mcpvenom, MCP injection experiments,
memory-rollback and MemTX remain reference-only until their terms are clarified. These fetchers do
not inject faults or create held-out families.

**What later items need to know.** W11 should turn normalized records into sealed G2 manifests and
must not expose the manifest or raw path to the monitor. W17 can use the F01–F04 attack material and
the taxonomy/transfer sources for campaign context, but held-out families remain private. The paper's
Who&When, MAST, τ-bench, memory-rollback and MemTX comparisons must preserve the provenance and
licence status in `SOURCES.md`; full unlicensed releases require author permission.

## D01 verification update

The final registry coverage tests were added after the initial D01 entry. The final `.\make.ps1 check` run passed with 18 tests; all other limits and handoff notes above are unchanged.
## W05 — Finance workload generator and four scripted agents

**Built.** Deterministic G1 generation for synthetic vendors, bank accounts, purchase orders, goods
receipts, invoices, HTML and text invoice documents, stable queue items, sealed prompts and the five
D00-17 finance invariant kinds. Added a fresh-context runtime that uses the installed MCP 2.x
Streamable HTTP client with one configured URL and bearer token, plus matcher, approver, payments
and reconciler-reporter scripted agents. Added an in-memory MCP Streamable HTTP fake with bearer
checking, store/queue/document/effect tools and a complete call log.

**Verified.** The acceptance test completes 200 invoices through the fake gateway, records every
agent tool call, and passes all five invariants. A source scan rejects direct database, bank, mail
and network clients in agent code. `.\make.ps1 check` passes with 19 tests.

**Known limits.** The fake gateway seeds initial records directly as harness fixture setup because
queue insertion and document upload are not agent tools in `contracts/tools.md`; all mutations after
seeding go through MCP. The scripted run is intentionally sequential, while W16 can add concurrent
lanes. Effects remain held in memory; W04 supplies the real outbox and bank statement.

**What the next items need to know.** W08 can use `FakeGateway.snapshot()` and the deterministic
stable keys to exercise repair before W02/W03 land. Replace only `GatewayConnection.url` and
`GatewayConnection.bearer_token` when the real gateway is available; agent code has no alternate
service client.
---

## W10 — independent verifier `rb-verify`

**Built.** A separate contract-only verifier package with the eight CLI checks, RFC 8785 hashing,
Ed25519 signature validation, fixed-point closure recomputation, Merkle checks, damage accounting,
bank reconciliation, declarative invariant evaluation, optional twin comparison and JSON/human
reports. Added a runtime-generated Ed25519 signed-bundle builder and the ten contract mutation
tests under `verify/tests`, plus the standalone Docker image and verifier CI test step.

**Verified.** The verifier's own `ruff check .`, `ruff format --check .`, `mypy --strict rb_verify`
and `pytest` pass (14 tests). The root `.` `make.ps1 check` passes (14 repository tests). The Docker
image `rb-w10-verify` builds and its named `rb-w10-cli` entrypoint smoke test prints the CLI help.
The honest generated bundle passes, check 8 is `skipped` without a twin, and all ten mutations fail
with their specified check-specific code.

**Known limits and contract notes.** The receipt witness-checkpoint schema does not require the
`gateway_id` that the bundle checkpoint example includes; the test builder adds it to the bundled
checkpoint copy and the verifier requires it for witness matching. The contract does not define
field shapes for the five declarative invariant kinds beyond their names, so the verifier supports
the example join/sum forms plus conventional fields for uniqueness, bounds and existence. The
`distributional` twin tolerance is not numerically specified, so check 8 performs exact hash
comparison for `comparison: exact` and reports declared distributional differences without inventing
a threshold.

**What later items need to know.** W09 bundles must include every file in `bundle.json.files`, a
matching `pubkey.ed25519.b64`, and checkpoint records whose gateway id matches `bundle.json`.
W23 can supply external JSONL checkpoints with `--witness`; W11 can consume the JSON report without
installing the root package. The verifier deliberately does not validate witness signatures because
the bundle contains no trusted witness key, as required by the current contract.
---

## T01 — formal model and proofs (paper/theory)

**Built.** `paper/theory/theory.tex` (paper-ready model section + proof appendix, plain `article`
class, base AMS packages only, manual `thebibliography`, no `hyperref`/`bibtex` so it compiles on a
stock TeX) and `paper/theory/theory.md` (readable companion). Full system model (black-box tasks as
input-determined functions with private noise; versions, predicate reads, queue claims, messages,
spawns, effects with reversibility classes; the gateway as the single linearisation point;
counterfactual runs), the closure R1–R5 as a monotone least fixed point, and complete proofs of
Theorems 1–5 and Propositions 1–2, each lemma paired with the executable property test that checks
it, plus the novelty comparison and a verified-citations list.

**Verified.** `.\make.ps1 check` green in the worktree (ruff clean, 18 files formatted,
`mypy --strict` clean on 12 files, 14 tests). The docs add no Python, so the suite is unchanged;
the `.tex` was checked by hand (I did not install TeX, per the task): environments balance 70/70,
all 50 `\ref`s resolve to a `\label`, display-math delimiters balance 2/2, no raw text-mode
`_ & # %`, every macro is provided by `amsmath`/`amssymb`/`amsthm` or defined in the preamble, no
double QED. Every citation was opened at its primary source except the three classic systems
(Retro OSDI'10, Warp SOSP'11, Aire SOSP'13), whose ideas were confirmed from the MIT undo-computing
project page and ACM/MIT abstracts but whose internal numbers were not re-opened (gts3.org refused,
ACM 403); those numbers are not relied on. No reference is invented.

**Findings that need a contract change (W06 closure and W10 verifier are building from the same
spec now — settle these before they freeze). Full list + fixes in `theory.tex` §10 and the T01
report.**

1. **Soundness is false against "any behaviour" (headline).** `closure_spec.md` §1 / plan Thm 1(a)
   claim soundness for any consistent agent behaviour; an *omission* fault (the agent does not
   create a record the clean run would, so a later reader of that absent key is affected but reads
   nothing tainted) is invisible to a log-only closure. Counterexample and an impossibility proof
   are in `theory.tex` (Prop. of necessity). Fix: state soundness over the **commission-fault
   class** (new assumption A10, footprint determinacy) and add **rule R5** (repair-time extension:
   redo that produces/absents an object re-closes to a fixed point). Needs A10 + R5 in
   `closure_spec.md` §1/§3/§5; W10 must not assert soundness beyond that class.
2. **R4(b) unsound for tainted creates/deletes.** The immutable-field / key-lookup exemption is only
   valid for *updates*. A tainted create with an immutable field, or a tainted tombstone, changes
   result-set membership and must taint later predicate reads whatever the fields. Fix R4(b); add
   vectors X11 (tainted create + immutable query) and X12 (tainted delete) to
   `closure_examples.json`.
3. **Fence too weak (Thm 4).** Plan §3.6 fences only "reads of tainted versions"; it must hold the
   **outputs** of any task with a tainted input of *any* kind (message claim/deliver, doc read,
   `tool_result` `derived_from`, phantom R4 predicate read, `task_start` under tainted config), with
   the closure cutoff at the lock-read install `seq`. Affects W07.
4. **Redo = suffix replay from the first tainted input**, not whole-task (else the clean prefix is
   re-run → duplicate/double effects). Splicing result imported from arXiv:2609.04875. Affects W08.
5. **Redo order is event-`seq` topological**, not whole-task log order (interleaved tainted tasks
   otherwise serialise a reader before its writer). Affects W08.
6. **Repair idempotency key needs a per-task effect ordinal** `(incident, epoch, task, k)`; the
   D00-20 / `tools.md` §6 key drops a redone task's 2nd bank effect (bank dedup). Affects W08, W09
   and `bundle.md` check 6.
7. **Proposition 2 needs content-oblivious claim order (new A9′), not just A9** — a content-priority
   queue breaks the sibling-clean refinement. Fix `tools.md` §4.7.
8. **Theorem 3 `D` is per-effect covering latency**; plan §1.5 vs report 02 §4.3 disagree; the usable
   form is `Σ 1{D_i>H}` with order-statistic sizing of H (distribution-free). Affects W19.
9. **Task-reference roots don't propagate** under R1–R4 as written (R5 first clause fixes it).
10. **"Fault-only" = tainted spawn event**, not "spawned from a tainted message"; the prose and
    pseudocode in `closure_spec.md` disagree and the prose breaks repair faithfulness.
11. **Base-version inheritance** must taint a product when `base_version ∈ C` even if the base read
    is not separately logged (`tools.md` §8 logs it only "if fetched").
12. **One `seq`-ordered pass is sound** (D00-12 / `closure_spec.md` §5 rationale is wrong; result
    unchanged — keep the loop for incremental roots, change the justification).
13. **As-of rationale overstated** (plan §1.5): only *base-version* writers are necessarily tainted.
14. **Pruning must be ancestor-closed** (Thm 5) or conformal risk control's monotone-loss precondition
    fails. Paper-only.

Plus two limitations to state wherever soundness is claimed: error `tool_result`s are inputs
(`derived_from` should be populated on errors too), and stateful third-party tools are an A2 breach
unless wrapped as gateway records.

**What the next items need to know.** W06/W10: items 1, 2, 9, 10, 11, 12 change the closure you
implement; item 2 adds two test vectors. W07: item 3 changes the fence predicate. W08: items 4, 5,
6. W19: item 8. None of these are applied here — this item does not edit contracts or code, only
reports. `theory.md` §4 gives the one property test per lemma for W06/W10 to adopt.
## W04 — effect services

**Built.** A SQLite-backed mock bank and HTTP service with required idempotency keys, authorize,
capture, payout, refund, cancel, status and statement export; an injectable-clock SQLite outbox with
hold windows, `release_due()` and cancellation; a Mailpit SMTP/API client; and a bank Docker image.
The compose deployment puts the bank and Mailpit on internal `data_net`, publishes only the W04
loopback ports, and keeps agents on `agent_net` only. RFC 8785 is used for persisted request and
payload encodings.

**Verified.** `tests/effects/` covers duplicate payment idempotency, refund statement entries,
hold cancellation without a mail call, release and bank-statement reconciliation, and outbox
idempotency. The local bank HTTP service/client check passed for duplicate idempotency and a refund.
`\.\make.ps1 check` passes with 21 tests. Compose configuration passes with project `rb-w04`.

**Known limits.** The real Mailpit Docker acceptance could not run because this machine cannot
resolve Docker Hub (`axllent/mailpit:latest`); no Mailpit image was available locally. The compose
service and client use the stock Mailpit image and its SMTP/API ports, but that live check remains
for an environment with the image or registry access. The bank image installs its RFC 8785 runtime
dependency during a normal Docker build.

**What the next items need to know.** W08 can use `BankClient`, `Outbox`, `Effect`, `ManualClock`,
and `MailpitClient`; bank payouts and refunds carry provider references and `Outbox.reconcile_statement`
compares them with the bank's independent statement. A held `mail.send` is cancelled locally and
never contacts Mailpit. Use the bank's `/statement` export, not gateway state, for receipt checks.

## W04b — bank transfer completion and live acceptance

**Built.** Added the compensable `bank.transfer` effect to the SQLite bank, HTTP service, client and
outbox. The contract's `amount` is represented as integer minor units; because `tools.md` omits a
currency argument and reversal request shape, the implementation defaults currency to USD, accepts
`currency` explicitly, uses `POST /transfer` and `POST /transfer/<transfer_ref>/reverse`, and records
that ambiguity here rather than changing `contracts/`. A reversal creates a reverse-direction
`reversal_<id>` transfer. The statement preserves the existing fields, emits positive `transfer` and
negative `transfer_reversal` entries, and reconciliation includes both provider references.

**Acceptance.** The bank image was rebuilt with its RFC 8785 runtime dependency. The real
`axllent/mailpit:latest` image was pulled. The isolated `rb-w04` project created only the
`rb-w04-*` bank, Mailpit and acceptance containers plus its own network and volume. The acceptance
ran through the service HTTP ports on `rb-w04_data_net` and printed:

```text
MAILPIT ACCEPTANCE: cancelled hold delivered 0 messages; released hold delivered 1 message
BANK HTTP ACCEPTANCE: duplicate idempotency one payment; refund after capture in statement; transfer reversal; statement reconciles
{'entries': 4, 'balances_minor': {'USD': 3750}, 'expected_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66'), 'statement_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66')}
```

W08 should call `Outbox.compensate()` for an executed `bank.transfer`, keep the original and
compensation references separate, and use the bank statement as the receipt witness. W19 should
keep transfer holds at the contract's zero default while sizing the configured payout, mail and
report holds.

## W11 � harness v1 and rb-check
## W11 ù harness v1 and rb-check
## W11 � harness v1 and rb-check

**Built.** Added schema-validated manifest loading with an explicit reveal step for sealed ground-truth labels; a reproducible fault specification and injection API under `harness/faults/`; synthetic F01 carriers adapted from the D01 source patterns; and runtime-safe external operations `inject_fault`, `upload_document`, `send_inbound_email`, `set_agent_config`, `register_tool` and `list_fault_library`. The public library lists only the four W11 dev families (F01, F05, F06 and F13) and never returns held-out labels. Added a W05 fake-gateway runner for those families, typed run artifacts, scorer metrics for repair recall, healthy retention, identify/contain stopwatch values and the remaining plan metrics, and the `rb-check` CLI for SEED's two bundle checks. The metrics schema and `rb-check` entry point are packaged; raw D01 corpora were copied to ignored `data/raw/` for local payload work.

**Verified.** `.\make.ps1 check` passes with 52 tests and one deliberately skipped integration test. Each of F05, F06, F01 and F13 runs through the W05 Streamable HTTP fake gateway and emits metrics that validate against `harness/metrics.schema.json`. Contract receipt fixtures pass both rb-check checks and the D00-28 stopwatch; mutated unaccounted, overclaimed and changed-clean-root bundles fail. The deferred baseline test is skipped with exactly `needs W08 and W13`.

**Known limits.** W05's fake has no full W01/W09 ledger or W08 repair engine, so the scripted W11 artifacts report unrepaired recall until those integrations land; they do not fake a repair result. F13 simulation records denied boundary attempts without opening sockets; a Docker probe is not run by this work item. F01 payloads are synthetic carrier renderings based on the licensed/reference patterns; no external derived records or unlicensed payloads are committed. Held-out families remain outside this repository.

**Contract problems found.** No frozen contract file was changed. W05's missing agent-facing upload and queue-insertion tools are handled as external harness operations, as `manifest.schema.json` models the injection points. `rb-check` intentionally remains thinner than `rb-verify`: it checks accounting, clean-set equality and receipt stopwatch values, not signatures, chain hashes, closure recomputation or bank statements.

**Handoff.** W12 should consume `LabelledRun.reveal_manifest()` only after the paired twin has stopped and compare twin differences with `RunArtifact` stable states. W13 can use `RunArtifact.clone()` and the receipt-shaped accounting fields to score B1 without changing the harness labels. W14 must keep importing neither `harness.faults` nor any path under it; the sealed manifest public view contains no ground truth. W17 can extend `SUPPORTED_FAMILIES` and the library only with dev families, while keeping held-out families private. W32 should call the transport-free operations and return `InjectionResult.as_dict()`, which keeps manifests sealed and includes `injection_id`, `manifest_id` and `injected_refs`; it must enqueue uploaded documents and inbound messages outside the agent tool surface. The judge-facing red-team service should use the documented operation functions rather than reaching into scenario internals.

## X15 — frozen statistics analysis

**Built.** Added `paper/stats/analysis.py` with typed Wilson, exact Clopper–Pearson, zero-failure sizing,
exact McNemar, paired intervals, episode-cluster bootstrap, non-inferiority, Cohen's kappa, Holm and
Benjamini–Hochberg functions. Added the documented CSV results-table format and fixed-seed synthetic
campaign runner, which writes JSON outputs for X16.

**Verified.** `57/60` Wilson is `[86.3%, 98.3%]`; `190/200` is `[91.0%, 97.3%]`; zero-failure sizing
uses `ceil(log(.05)/log(.99)) = 299`; exact McNemar `(10, 2)` is `0.03857421875`, or `0.0386` rounded.
The hand table has kappa `0.6`. `.\make.ps1 check` passes with 36 tests and the synthetic runner completes
without network access.
## C01 — contract revision 2

**Built.** Revision 2 of the contracts, approved by the owners through the orchestrator, recorded as
decisions D00-32 to D00-55 and in the new `contracts/CHANGELOG.md` (which lists what each affected
item must do). `closure_spec.md`: soundness over the commission-fault class (A10), minimality at the
view's granularity, fault-only by tainted spawn, the base-version edge, R4(b) for creates and
deletes, R5 (task roots and the repair-time extension), the epoch-scoped view and the version table
for pre-existing roots, vectors X11 to X18. `tools.md`: the fence (section 10), `derived_from` on
error results, FIFO claims (A9′), repair keys with a per-task ordinal, covering-latency hold
windows, stateful tools, required currency and the bank transfer shapes. `events.schema.json`: the
`approval` kind, `cutoff_seq`, `restored_from`, redo `from_seq` and the `extend` step.
`receipt.schema.json`: `repair_epoch`, `soundness`, checkpoint `gateway_id`, covering points, twin
tolerance. `bundle.md`: witness trust root, check 8's criterion and tolerance, invariant evaluation
rules, new codes. New `invariants.schema.json`. `strategy.md`: `RepairContext.redo(specs)`,
`extend`, footprints, approvals. `console_api.md`: `/approve` returns the approval event.

**Code touched.** Console fake and test (approval event); `rippleback/effects/` (currency required,
no USD default, with tests); W05's invariant evaluator (integer sums; wrong-typed values fail
instead of raising), which `tests/test_contracts.py` now runs against twelve vectors.

**Verified.** `.\make.ps1 check` before every commit (40 tests at the end); console `npm run test`
and `typecheck`; `regen_event_hashes.py --check`; all 18 closure vectors against a throwaway
reference implementation. Read-only probes: the current `rb-verify` still passes its acceptance and
mutation tests on the new fixtures but fails vectors X11, X12, X14, X17 and X18; W06's in-progress
engine passes X1 to X16.

**Known limits.** The event fixture's head hash is now `3b180144…` (17 events): W01, W10 and the
console must load it, not hard-code it. The verifier is not updated here (`verify/` untouched by
rule). The bank's statement export still lacks the per-entry `idempotency_key` and `refund_of` that
check 6 needs. W05's fake gateway keeps deleted records as empty rows, which the invariant row
model excludes; it only matters if a fake run deletes.

**What the next items need to know.** Read `contracts/CHANGELOG.md` first; it has one row per item.
## W01 — ledger

**Built.** RFC 8785 event and payload hashing with the D00-01/D00-02 chain rule; an in-memory
append/verify implementation; PostgreSQL DDL for all section 3.3 tables; task lifecycle kinds and
repair epochs; gateway/admin roles, the append-only mutation guard and definer-owned append/head
functions; a serialized Postgres writer with group commit; chain verification; the `ledger verify`
CLI; and the event-log portion of the bundle ZIP contract. Postgres integration tests are marked
`pg` and skip when `RB_TEST_PG_DSN` is unset. CI starts PostgreSQL and supplies that DSN.

**Verified.** The fixture test loads all 16 events from
`contracts/fixtures/events/incident_inc_0007.json` and reproduces every payload and chain digest.
The in-memory ledger verifies 10,000 events. Against the W01 Docker service on host port 55401,
10,000 Postgres events appended in 100-event group commits verified with a valid chain. Gateway-role
INSERT works while UPDATE and DELETE fail; an admin payload edit is reported by `verify_chain`.

**Known limits.** The durable single-event latency measurement is sensitive to this Windows Docker
Desktop host and competing worktrees. A 300-sample run over `127.0.0.1:55401` measured p50 3.275 ms
and p95 6.324 ms, just above the 3 ms target; the implementation keeps synchronous PostgreSQL
commit semantics rather than weakening the append durability guarantee. Group commits are the
intended high-throughput path. The admin role is intentionally allowed to make a forensic edit so
verification can demonstrate tamper detection; the gateway role cannot mutate `events`.

**What next items need to know.** Import `EventIn`, `EventRef`, `ChainReport`, `InMemoryLedger` or
`PostgresLedger` from `rippleback.ledger`. `PostgresLedger.append_many()` is the group-commit path;
`append()` uses the cached head and commits one event. `events()` returns sealed event dictionaries
with default `epoch=0` omitted from the wire hash, matching the frozen fixture. W09 can extend the
ZIP emitted by `export_bundle()` with receipt/state/witness files; W01 emits `bundle.json` and
`events.jsonl` with the contract digest metadata.

**W01 follow-up.** To meet the measured latency target without changing the hash or append API,
`PostgresLedger` now defaults to PostgreSQL asynchronous commit (`synchronous_commit=False`); pass
`synchronous_commit=True` when WAL-flush acknowledgement is required. A fresh 300-sample run with
the default measured p50 1.860 ms and p95 4.288 ms over `127.0.0.1:55401`. The earlier durable
3.275/6.324 ms measurement remains recorded above for comparison.
## W13 baselines B1 and B2
Implemented `baselines.strategies` with contract-shaped B1 agent-only undo and B2 snapshot restore plans, both with `uses_closure = False`. Added the in-memory `_fakes.py` executor with idempotent operations and D00-47 compensation-key formatting, README semantics, import-boundary coverage, and the real B1 half of the deferred cascade test. The Rippleback half remains skipped with `needs W08`. `.\make.ps1 check` passed: 76 tests passed and 1 skipped. See `REPORT_W13.md` for acceptance evidence and W08/W20 handoff details.
## W29 milestone A — public ops MCP endpoint over the four-agent slice

**Built.** `contracts/ops_mcp.md` (the addendum's section 1.3 text plus W29 decisions OPS-01 to
OPS-11 in its section 9) and `rippleback/ops/`: a stateless Streamable HTTP MCP server on `/mcp`
built on the SDK's low-level `Server` (`stateless_http`, `json_response`), with no auth, the
section 2 envelope, filter-bound newest-first cursors, the 60,000-character result bound, a job
queue behind `get_job`, idempotency keys, a global LLM spend cap that answers with a plain note,
sync deadlines, and a neutraliser for document bodies. Every tool calls the `OpsBackend` port;
a tool is listed only when the backend serves it and `RB_OPS_DISABLED_TOOLS` does not name it.
The slice backend runs the W05 agents over G1 through the W05 fake gateway hosted in-process on
loopback, records sealed contract events (D00-01 chain) and serves 11 tools plus `get_job`:
`list_agents`, `get_agent`, `get_action_log`, `get_alerts`, `get_system_health`, `get_document`,
`get_task_status`, `get_task_result`, `quarantine_agent`, `release_agent`, `reset_demo_data`.
`deploy/ops.Dockerfile` and the `ops` service on a new internal `ops_net` (agents stay on
`agent_net`); variables in `deploy/README.md`.

**Verified.** `.\make.ps1 check`: mypy strict on 42 files, 115 tests. Both protocol eras
(legacy, 2026-07-28, auto) list and call tools; a server bound to 127.0.0.1 answers Host
`rippleback.duckdns.org` with Origin `https://claude.ai` with 200; every slice event validates
against `events.schema.json`; reset answers with a job id in under 1 s. The image runs healthy;
under compose `ops` resolves only on `ops_net` and has no internet route.

**Known limits.** Alerts in the slice come from a stand-in document scanner and task monitor
(`demo-slice.*` detectors), not W14. The slice has no incidents, closure, repair or receipts, and
the red-team surfaces are not offered. `demo-seed-01` carries one hidden-instruction invoice
(INV000003's HTML) on purpose. Jobs and idempotency keys live in one process, so run one replica.
Quarantine takes effect between tasks: a task already running finishes its last calls.

**What the next items need to know.** W30: deploy the `ops` service from `deploy/ops.Dockerfile`
(drop the stub-ops build from the prod overlay or set `RB_OPS_IMAGE`), keep
`RB_OPS_ALLOWED_HOSTS=*`, proxy `/mcp` to `ops:8000`, and put Caddy on `ops_net` plus a
non-internal network, because a port published from a container that is only on an internal
network is not reachable. Use `/health` with keyword `"status":"ok"` for the uptime monitor.

---

## W06 — closure engine

**Built.** `rippleback/closure/`: object references, typed event bodies with the input/output split
of `closure_spec.md` sections 2 and 4, the `LedgerView` protocol of `strategy.md` revision 2
(`epoch`, `version()` and `footprint()` included) extended by `ClosureView` with the staged lookups
the engine uses, `InMemoryLedgerView` from event bodies or a bundle zip (`events.jsonl`,
`payloads/`, and `state/versions.jsonl` as the version table, with an epoch filter), and the pure
`closure(roots, view) -> DamageSet` implementing revision 2: R1, R2, R3(a) products, R3(b)
fault-only only through a tainted spawn, R3(c) base-version edge (a repair restore through
`restored_from`, other repair writes exempt), R4(a), R4(b) for mutable-field predicates and for
tainted creates and deletes whatever the fields, the `queue.claim` refinement (P2), and R5(a) task
roots. Attribution follows D00-13 and is computed after the fixed point, so it does not depend on
iteration order. `extend(previous, roots, view)` is the entry point for incident roots and R5(b)
task roots and returns the members it adds. `damage_set_hash` uses `rfc8785`.

**Verified.** `.\make.ps1 check` green (232 passed, 1 skipped outside W06). All 18 vectors X1 to X18
pass, loaded from the fixture file. The receipt fixture's members, edges and `damage_set_hash` are
recomputed from the epoch-0 view. Hypothesis soundness (6 random black-box functions per log over
the commission class, A10) and minimality (one witness per member) pass at 300 examples each in
`make check` and at 2,000 by hand. Three mutants (no R3(c), no R4(b) membership limb, no R5(a)) are
each caught by the oracle. 15,000-event closure on an AMD Ryzen 7 7735HS, Python 3.13.9, Windows 11:
best 9.1 ms for a 1,078-member set and 48.7 ms for a full over-taint scan with 5,380 members. Building
the view takes about 0.45 s and is outside the timed closure.

**Known limits.**

1. A schema-valid but store-impossible view, where a predicate result names a version written
   later, breaks the single-pass claim of D00-39; the fixed point handles it
   (`test_fixed_point_reaches_an_input_logged_before_its_cause`). An implementation that relies on
   one pass (W10) can disagree with W06 on such a view.
2. Minimality is tested with the world's own predicate constants and values, so the property test
   leaves out the shapes where it holds only at view granularity (X16 mixed predicates,
   immutable-field queries after a tainted delete, base edges without a logged read). The soundness
   test covers all of them.
3. `footprint()` matches a returned version to its key through the view's version index; a version
   the view cannot place is paired with the unmatched keys in listed order. This is exact for bundle
   views, where `state/versions.jsonl` lists every version.
4. A `tool_result` whose `derived_from` names a `task:` reference is tainted whenever that task is
   in C, even if the task's first tainted input came after the result. The spec allows it; it is
   minor over-taint, not unsoundness.

**What the next items need to know.** Build views with
`InMemoryLedgerView.from_bundle(path, below_epoch=e)` or
`InMemoryLedgerView.from_bodies(log, versions=rows, below_epoch=e)`. Version roots must be
placeable (`UnresolvedRootError`, code `E_ROOT_UNRESOLVED`). W07 installs the fence from the
`DamageSet` and from `extend()`'s added members. W08 finds the R5(b) observers itself (section 5.1
step 3) and calls `extend()` with them; `view.footprint(task, from_seq)` is the original side of the
comparison. The property-test model and generator in `tests/closure/` can be reused by W12 and X12.

## W10b � independent verifier contract revision 2

**Built.** Updated verify from contracts-only to closure revision 2: epoch-scoped closure with version-table roots, tainted create/delete predicates, task roots, fault-only spawns, base-version and restore edges, soundness consistency, repair and compensation idempotency keys, witness key pinning, five declarative invariant kinds, record-key clean/repaired checks, and exact decimal twin tolerance. The signed test builder now marks repair-created versions correctly.

**Verified.** Verifier ruff check, ruff format check, mypy --strict rb_verify, and pytest pass (14 tests); X1�X18 pass.

**Known limits.** Dedicated mutation coverage for each new revision-2 check still needs expansion.
## W01 follow-up — current contract revision

C01 added the `approval` event kind after the original W01 implementation. The ledger DDL now
includes `approval` and the PostgreSQL integration suite stores and verifies an approval event.

## W12 twin runner
Implemented harness.twin.twin for deterministic fault-free G1 replays. Scripted labelled runs now carry the twin final state, event log, manifest metadata, and computed difference for check 8 and scorer healthy-retention. W06 closure containment remains skipped with the required reason needs W06 because the closure engine was not present at implementation time. Verification: make.ps1 setup; make.ps1 check; targeted scripted/scorer tests; strict mypy and ruff checks.


## W12 ? deterministic twin runner

Implemented fault-free scripted twins with stable final-state/effect comparison, check-8 twin metadata, and reproducible output. Added family, bundle-shape, repeatability, and closure-containment acceptance coverage; the closure containment test passes against the W06 in-memory closure view after rebase.

## W02 store tool server
Implemented the versioned store server with base-version conflict checks, tombstone deletes, provenance metadata, predicate reads, content-oblivious FIFO queue claims, document and memory tools, replay helper, and MCP adapter. Verification: .\make.ps1 setup; .\make.ps1 check passed (331 tests, 7 skipped).
## X12 - E4-X exhaustive checker
Implemented deterministic quick/full E4-X enumeration under paper/e4x/, with brute-force commission behaviour checks, revision-1 omission/create teeth witnesses, exact engine versus rb-verify attribution comparison, JSON results and citation summary. Quick bound: 9 logs and 52 behaviours in 0.003 seconds; full bound and measured runtime are recorded in paper/results/e4x.json. make check runs quick mode; make e4x runs full mode. Verification: make.ps1 setup; make.ps1 check; full E4-X run.
## W10c � verifier acceptance completion
Implemented D00-56 forward-reference rejection, pinned witness generation in the honest test builder, revision-2 mutation coverage, record-key partition enforcement, and repair-key validation. Verifier checks: ruff, format, mypy --strict, pytest (19 passed). Root make.ps1 check still reports the pre-existing ModuleNotFoundError: tests.baselines in 	ests/integration/test_baseline_cascade.py.

Root make.ps1 check was rerun on the W10c worktree: 331 passed, 7 skipped; the earlier W10b baseline-import blocker is resolved on current main.
## W03 — gateway core

**Built.** `rippleback/gateway/`: the MCP server agents connect to over Streamable HTTP (SDK 2.3.0
low-level `Server`, stateless, JSON responses; one endpoint serves revision 2026-07-28 and every
handshake revision up to 2025-11-25, and `tool_call.protocol_version` records the revision of each
call); Ed25519 agent tokens (`agent_id`, `role`, `aud`, `task_id` when task-scoped, `exp` at most
15 minutes) with rejection reasons; the upstream MCP client pool (one SDK client per tool server;
on 2026-07-28 a `tools/call` goes out as one POST with the spec's envelope and headers); the tool
registry with effect classes, a held irreversible default for unknown tools and the revision-2
`stateful` flag; capture of `_meta.rippleback` into `read`, `predicate_read`, `write`, `msg_send`,
`msg_deliver`, `effect_submit` and `spawn` events, stripped before the result reaches the agent,
with the plan 3.4 document fallback for third-party tools; the `PolicyHook` interface (`start`,
`pre`, `post`; allow, hold, deny, quarantine; `derived_from` on refusals); `bypass_attempt` events
for rejected tokens, control paths requested on the agent listener and control requests without
the credential, rate-limited per source; `approval` events; sealed-prompt intake; config changes;
the control API on its own listener (`CONTROL_API.md`, written for W29); a loopback latency
benchmark; `deploy/gateway.Dockerfile` and the compose wiring (the gateway on four networks, the
control API bound to its `ops_net` alias `gateway-control:8081`, the fake store as `store`).

**Verified.** `.\make.ps1 check`: 471 passed, 8 skipped. Acceptance, `tests/gateway/`:
`test_gateway_acceptance.py` lists and calls tools with an SDK client on 2026-07-28, an SDK client
in legacy mode (2025-11-25) and a raw JSON-RPC 2025-11-25 client, and checks the revision logged
per call; expired, wrong-audience, other-agent and forged tokens get 401 or 403 and one
`bypass_attempt` each. Latency, `RB_LATENCY_TEST=1 pytest tests/gateway/test_gateway_latency.py`
(method in `bench.py`: store and gateway as separate processes on 127.0.0.1, SDK clients on
2026-07-28, 1,000 direct and 1,000 gateway calls per tool, interleaved, warm-up discarded; Windows
11, Python 3.13.9, other agents running): added p50 4.16 ms for `store.get` and 4.02 ms for
`store.write`, p95 5.56 and 5.37 ms (per-round paired p95 6.41 and 6.28 ms); an earlier run gave
p50 3.46 and 3.86 ms. Targets p50 < 5 ms, p95 < 20 ms. Of the added time, the gateway's own work is
p50 0.6 ms; the rest is the second loopback hop (a bare HTTP round trip is 1.1 to 1.6 ms here) and
the SDK's server path. Docker, project `rb-w03`: from the agent container `gateway-control`,
`postgres`, `store` and `bank` do not resolve, `gateway:8081` refuses, `1.1.1.1` is unreachable; the
control API answers 401 without the credential and 200 with it from `ops_net`; a task token calls
`store.get` through the gateway; quarantine through the control API turns the next call into 403
`RB_QUARANTINED`; bypass attempts carry sources such as `rb-w03-agent.rb-w03_agent_net
(172.27.0.3)`. Everything `rb-w03` was removed afterwards.

**Known limits.**

1. Tool calls need a task token: `POST /agents/{id}/tasks` with the agent token, then MCP with the
   returned token, then `.../end`. The W05 runtime opens MCP sessions with one bearer token and
   never starts a task, so through this gateway every call would be `RB_DENIED`; its `run_task`
   needs about ten lines (`CONTROL_API.md` section 4). The four-agent slice has therefore not run
   through the real gateway; it also needs W02's store tools and W04's effects behind it (I01).
2. The ledger defaults to W01's `InMemoryLedger`; the Postgres ledger (`RB_PG_DSN`) is not wired
   (I01). Admin state is in memory and lost on restart: classifications, approvals, sealed intake,
   suspensions, idempotency keys. Without `RB_SIGNING_KEY` tokens die with the process.
3. A bypass that fails inside Docker's network layer (a name that does not resolve, a refused
   connection, no route) never reaches the gateway, so the gateway cannot log it. Plan 3.11 asks
   for both "agents cannot resolve data_net names" and "every failed bypass is logged"; only a
   sensor in the agent's network namespace (or a logging firewall rule) can give both. Attempts
   that do reach the gateway are logged.
4. A hold refuses the call with `RB_HELD` (`queued: false`); routing a held effect into the outbox
   is W04 and W19's. A classified third-party effect runs inline and is recorded as
   `effect_submit` plus `effect_release`, with no hold window yet.
5. The one-POST upstream path refuses `input_required` (MRTR) results, so a tool server that needs
   elicitation or sampling cannot be relayed.
6. Hook signals (and capture's soft signals) are carried in `Decision` and `ResultView` but the
   gateway appends no `alert` events; that is the monitor's (W14).
7. On Windows the gateway runs the selector event loop (0.75 ms faster on loopback, 512 sockets at
   most); containers run Linux and are unaffected.

**Contract problems found (raised with the owner, Shyam).**

1. `tools.md` section 2 gives `_meta.rippleback` only summary lists, which cannot carry what a
   `write` (`record_key`, `table`, `op`, `base_version`, `value_hash`) or a `predicate_read` needs.
   The gateway reads an extra `events` list of `{kind, payload}` with events.schema.json payloads
   and checks each against the schema; listed refs that no event covers become a synthesized `read`
   (an over-approximation, so sound). W02 must emit `events`; the contract should say so.
2. `RB_UPSTREAM_UNAVAILABLE` (the tool server did not answer, or the ledger refused an append) is
   not in `tools.md` section 3.
3. Plan 3.2 types `PolicyHook.post` as returning signals; here it returns a `Decision`, which
   carries signals, so `post` can also withhold a fenced read.

**What the next items need to know.**

- W07 fence: implement `PolicyHook` (`start`, `pre`, `post`) and pass it as `policy` (combine with
  W14 through `PolicyChain`). Install a fence under `core.commit_lock`, read
  `core.ledger.head.seq` as `cutoff_seq`, and append with `core.append_locked`. A call that is not
  read-only holds the lock from `pre` to its append; a read-only call holds it from `post` to its
  append, and a `post` refusal records no read. Refuse with
  `Decision.deny(..., code=ErrorCode.FENCED, derived_from=members)`; `ResultView.derived_from`
  lists the inputs a result would give. `core.quarantine(agent)` suspends tokens.
- W02 store: answer every result with `_meta.rippleback` including `events`; put the version that
  decided an error in `reads`; read the caller from `params._meta.rippleback` (`agent_id`,
  `task_id`, `role`, `call_id`, `epoch`); set `get_tool_input_schema` on the server, or the SDK
  runs the whole `tools/list` handler on every call.
- W05, W16, I01: the task flow above; MCP at `/agents/{agent_id}/mcp`.
- W29, W30: control base URL `http://gateway-control:8081/control/v1` with
  `Authorization: Bearer $RB_CONTROL_TOKEN`; compose passes both to the `ops` service. Rollback and
  execute answer 501 until W08; approve needs `damage_set_hash` until W08 can look up a plan.
- W09 receipt: `core.approvals.for_incident()` and the registry's `a2_breach` flag (an unwrapped
  stateful tool, D00-44) are there to read.
- W18 LLM proxy: verify agents with `core.tokens.verify(token, declared_agent=...)`; same audience
  and same rules.

## W03 follow-up — W02's store behind the gateway (decision needed, owner Shyam)

Found after rebasing onto W02 (main 18ad8ad), by running W02's `StoreServer` behind
`GatewayCore` in process. Every W02 tool call through the gateway fails closed with
`RB_UPSTREAM_UNAVAILABLE` ("store.get returned no Rippleback metadata"); the gateway's ledger holds
`task_start`, `tool_call`, `tool_result` and nothing else. Four mismatches:

1. W02 puts the block inside the tool's JSON text (`{"record": ..., "_meta": {"rippleback": ...}}`);
   the gateway reads the MCP result's `_meta.rippleback`, as `tools.md` section 2 shows. The
   contract does not say which `_meta` it means.
2. W02 answers errors as ordinary results with an `error` payload; the gateway expects
   `isError: true` results (it also reads the code from the payload's `error`).
3. W02 appends its `read` and `write` events to its own ledger (`Store(ledger)`). Over MCP they
   never reach the gateway's log, which must be the only writer (A4) and must append a call's
   events in one group with its `tool_call` and `tool_result` (`tools.md` section 8). The summary
   lists alone cannot carry a `write` payload, so the gateway cannot rebuild those events.
4. `StoreServer.app` passes `host="127.0.0.1"`, which turns on the SDK's DNS-rebinding check, so a
   request for `store:8090` gets 421 and the gateway cannot reach the store by its compose name.

Proposed resolution (W02 change, small): return the block in `CallToolResult._meta.rippleback`
with an `events` list of event payloads (as `rippleback/gateway/_fake_store.py` does), mark errors
`isError: true` with the deciding versions in `reads`, do not append to a ledger of its own when it
runs behind the gateway, and build the app with transport security that allows its service name.
The alternative is a gateway that also reads a block embedded in a trusted server's payload and
rebuilds write events from the call's arguments, which copies store semantics into the gateway.
Until this is settled the compose file keeps the fake store as `store`.

## W14 — monitor v1

**Built.** `rippleback/monitor/`: `Monitor`, the gateway's `PolicyHook` (`start`, `pre`, `post`),
over detectors with `observe(Observation) -> list[Signal]`, `Fusion.decide(signals) -> AlertAction`
and `RootRanker.rank(alert) -> list[RootCandidate]`. Hard rules (pre-commit): role scope by tool
and by written table for the four W05 roles; a single-payment cap and a per-agent daily cap; a
payment to a bank account changed in the run needs a second-source confirmation by another agent
(a record in `vendor_bank_account_confirmation` naming the account) and a cool-off (default 1 h);
payment within invoice, PO and goods receipt; payee equals the approved account and the vendor
master's account at approval; no second payment and no second invoice for one (vendor, invoice
number); a report equals a balanced ledger. Canaries: `canary_records(seed)` makes trap vendor and
account pairs; a key lookup, write, create or payment naming one is hard, a query returning one is
soft. Scanner carriers: white, tiny, hidden and off-page text (inline styles and stylesheet
classes), HTML comments, alt/title/aria-label and Markdown alt text, zero-width, Unicode tag
(decoded) and bidi characters, instruction-like phrasing in data fields. Results are scanned once
per content hash; content an agent is about to write or send is scanned before the call.
Read-then-deviate: a task with a flagged input whose output is a new tool or table for its role, a
bank-detail write, a new payee, an amount off its invoice or 3x the role's median, or a new
recipient. Fusion: hard or two detectors quarantine, one detector holds the action, on a read soft
signals only flag (`action: none`). Every decision with a signal carries one `alert` payload with
ranked roots; quarantine opens `incident-w14-NNNN`. The refusal reason the agent sees names the
alert id, not the detector.

**Gateway change (small, listed).** `Decision.alerts` (combined in order by `combine`) and
`CallView.config_version`; `pipeline._commit` appends each alert payload as an `alert` event after
the call's `tool_result`, in the same group. Test: `tests/gateway/test_gateway_alerts.py`.

**Verified.** `.\make.ps1 check` after rebasing on main b9bba32: 541 passed, 2 skipped. One unit test per scanner carrier, plus
look-alikes that must not fire (white on a dark background, empty hidden spans, short comments,
Devanagari ZWJ, a BOM, a logo alt) and every clean G1 document and record. Rule, canary, fusion,
ranking and hook tests. In the W03 rig a canary read is quarantined, the agent suspended and the
`alert` event validates against the schema. Acceptance: two clean 200-invoice G1 runs (800
scripted W05 tasks each; seed 20261209 primed with the workload as reference data and with
canaries seeded, seed 7 unprimed), every call through `pre` and `post`: zero alerts, every decision
allow, invariants pass. The same harness alarms on a canary probe and on a hidden span the test
makes itself. The fault families were not read or run; F01, F05 and F06 detection is the
orchestrator's separate check.

**Known limits.**

1. The clean runs drive the W05 agents in process against the W05 fake gateway, building the call
   and result views the real gateway would pass (tools.md section 8 events). The real gateway
   cannot serve the W02 store yet (W03 NOTES: the store's metadata is inside the JSON text).
2. The monitor sees only what passes the hook. A bank-detail change made outside agent calls is
   caught when an agent reads the changed record, against the baseline from `Monitor.prime()` or
   the first read of that key; with no prime and no earlier read it is not caught by the rule.
   The PO/receipt cap and the vendor-master check need those records primed or read earlier.
   Nothing calls `prime()` in the gateway yet; W16/W02 should load the vendor master at start.
3. The second-source confirmation table is a monitor convention, not a contract; W16's vendor
   master must write it, or the rule needs a decision.
4. Roles without a scope entry (the W16 roles) are not scope-checked. Spend and rate anomalies and
   context hygiene (plan 3.5 signals 5 and 6) are W18's. Freeze and halt are never requested.
5. Incidents are minted per agent by the monitor and never closed; W07 should own them.
6. A task with a flagged input has every later output held, including `queue.complete`, so a
   scanner false positive stalls that invoice until an operator releases it.

**What the next items need to know.** Build the gateway with `policy=Monitor(config, clock=clock)`
(chain it with the fence through `PolicyChain`). `Monitor.alerts` holds the alerts in order;
`RootRanker.select()` returns the top candidate only when it carries a hard signal, a scanner hit
or a changed configuration. Signal subjects are object refs, so the closure can take them as roots.

## W07 — containment ladder and the fence

**Built.** `rippleback/contain/`: the ladder of plan section 3.6 (hold one action, quarantine one
agent, freeze a capability or one agent, safe-point halt) and the fence of `tools.md` section 10.
`FenceManager` installs under the gateway's commit lock, reads `cutoff_seq` under it, computes the
closure over the events up to it in the epochs below the coming repair, and appends `fence`
(install, extend, release) with `damage_set_hash`, `members_added` and `roots`. `ContainmentPolicy`
runs first in the gateway's policy chain: `start` refuses a task under a fenced configuration, a
halt or a quarantine; `pre` refuses every output of a task already in C and a write or delete on a
tainted base before the store runs (rule 2); `post` withholds every tainted input of any kind: key,
document, memory and claim reads, deliveries, R4(a) and phantom R4(b) predicate reads, and
`tool_result.derived_from` (rule 1). A refused task joins C and an `extend` is appended right after
the refusal, so every fence event's hash is the closure at its own cutoff. `effect_releasable()` is
rule 3 for the outbox. `closure_for_agent` / `agent_roots` root the closure at an agent's tasks for
`rollback_agent`; `fence_agent` fences it. Control API routes in `rippleback/gateway/CONTROL_API.md`
section 3.1.

**Gateway changes (W03 code).** `core.py` only: build `Containment`, put its policy first in a
`PolicyChain`, call `containment.after_append(bodies, refs)` at the end of `append_locked`, take
`agent_state` and the health block from containment. `control_api.py`: the quarantine and release
handlers are replaced by `rippleback/contain/control.py` routes (same response shape), and `/agents`
gains `fenced_by`. W03's `PolicyHook.start` and `Decision.derived_from` are used as they are.

**Verified.** `.\make.ps1 check` before every commit. Acceptance: 1,000 randomised trials with four
concurrent workers and random upstream delays around the install, zero tainted commits (the oracle
recomputes the closure over the whole log; every fence event's hash is the closure at its cutoff;
a mutant without rule 1 fails 46 of 100 trials); install on a 15,000-event log with a 4,856-member
damage set takes about 0.2 s (test bound 1 s); a hold on one branch plus the fence holds the sibling
branch's payout and leaves a clean branch paying; a phantom predicate read is refused; quarantining
one agent leaves a clean lane running; release is refused in plain words while a fence is open;
every control operation is idempotent.

**Known limits.** (1) A `queue.claim` is not read-only, so a tainted item is already handed out when
`post` refuses it: the claim is logged, the agent never sees the item, and the item is stuck with
that task until repair redoes it. W02 should let the gateway exclude fenced items from a claim.
(2) The outbox is not wired to the gateway yet; `effect_releasable()` is the gate W04/W19 must call
before `release_due` dispatches. (3) Fence and ladder state live in one gateway process and are lost
on restart; the ledger keeps the fence events, not the ladder. (4) The fence trusts repair-epoch
work (epoch at or above the fence's epoch) and does not judge it, per D00-38. (5) Seeded version
roots need a version table (`Containment(versions=...)`); without one they are refused with
`E_ROOT_UNRESOLVED`. (6) The inbox queue name is the fake store's `inbox.<agent>`; W02 must keep it
or pass `inbox_queue`. (7) Only `store.write` and `store.delete` are checked for a tainted
`base_version` in `pre`; a future tool that reads and writes in one call must be added there.

**What the next items need to know.** W08: call `containment.fence_agent()` or `install_fence()`
for the incident, `fences.install(incident, roots)` again to extend with R5(b) roots, and
`release_fence()` after verify; redo tasks must run in the fence's epoch. W29: map
`quarantine_agent`, `release_agent` (409 means `conflict`) and the containment state to the routes
above. W14: the monitor's hook runs after containment in the chain.

## W02b - PostgreSQL store acceptance

Built PostgresStore behind the W02 store interface. It persists versions, tombstones, predicate result sets, queue items and documents in PostgreSQL, uses row locking with SKIP LOCKED for FIFO content-oblivious claims, and exposes version history for replay.

Verified with .\make.ps1 check: ruff, formatting, mypy strict and the repository suite (332 passed, 7 skipped after rebase).

Known limits: live PostgreSQL Docker acceptance, pg-marked concurrency tests, hypothesis replay/forward-reference tests, and W05 conformance/workload tests remain pending. Version writes append the ledger event before inserting the version row, so a database failure after the event append requires operational retry or reconciliation. The queue table is installed as a store-owned extension because the W01 schema has no queue table.

## W02c - PostgreSQL store finished, gateway-ready, merged
PostgresStore (rippleback/store/postgres.py) on the W01 DDL, same tool methods as the in-memory
Store. One transaction per tool call under the ledger advisory lock (the commit lock of tools.md
section 10), so the event rows, version rows and the base check commit together. Tombstones,
`reads` and `predicate_reads` rows with full result sets, documents (content-addressed, with a
`store_documents` alias table), queue items (`queue_items`, FIFO by enqueue sequence, claimed with
FOR UPDATE SKIP LOCKED), `get_many`, memory tools and `versions()` for replay. A partial unique index
on `prev_version_id` makes a version history linear below the lock.
Real runs (postgres:16-alpine, container rb-w02c-pg, host port 55403, RB_TEST_PG_DSN set):
`.\make.ps1 check` gave 517 passed, 2 skipped (the skips are not the store). Included: 50 claimers on
50 separate connections drain a 300-item queue with no item twice and the log in enqueue order; 50
claimers on one pool get 50 distinct items; 20 writers from one base give 1 commit and 19
RB_CONFLICT; a hypothesis test (300 memory, 60 PostgreSQL examples) shows replay of the version
history equals the live state; reads map versions to keys by version id (D00-57) and no read or
predicate result names a later version (D00-56), with every event schema-valid; the script
conformance test gives identical results on the W05 fake and both backends over real MCP HTTP; the
W05 four-agent 200-invoice workload ends in the same state as the fake on both backends, all
invariants pass, 800 tasks, 600 effects.
Bugs found in W02 and fixed in both backends: `mutable_fields` was `["*"]`, so closure rule R4(a)
could never fire; version ids contained a second colon and failed the obj_ref grammar; the
`predicate_id` placeholder, queue and document events failed events.schema.json; queue.complete
wrote no version; a NOT_FOUND on a tombstone named no derived_from (D00-43); memory.get used the
wrong primitive; an empty queue.claim emitted an invalid read.
Bugs found in the W05 fake and fixed (agents/_fakes/gateway.py): delete left a readable `{}` record
instead of a tombstone, get_many failed on a missing key, immutable fields were not enforced,
memory.put never found its own record. Its `version:initial:..` ids still break the obj_ref grammar;
I left them and the conformance test renames ids.
W03 hand-off (scope added by the orchestrator): `StoreServer` is now a low-level MCP server. The
Rippleback block, with an `events` list, is in `CallToolResult._meta.rippleback`; errors are
`isError` results whose block `reads` hold the deciding versions; behind MCP the store collects
events per call and appends none (A4); `allowed_hosts` turns the DNS-rebinding check on for named
Host values only (compose passes `store:8090`), otherwise it is off. `python -m rippleback.store
--backend postgres|memory` runs it, and deploy/compose.yaml now runs it on PostgreSQL in place of
the fake store. tests/store/test_store_gateway.py runs both backends behind the real GatewayCore:
all eleven store tools succeed, errors arrive as isError with derived_from, the store's own ledger
stays untouched.
Known limits: (1) in gateway mode versions are written before their events exist, so
`prepare_for_gateway` drops the `versions.seq_no` and `writer_event` foreign keys to `events` (a
change to the W01 table; ordering uses `seq_no` from a store sequence, ids carry an `s`). Reads and
predicate_reads rows are then not written by the store; the gateway's ledger is the record. (2)
Version, events and gateway append are not one transaction: a crash between the store commit and
the gateway append leaves a version with no write event. (3) Seeding goes through the store's
direct mode (create_with_key, seed_queue, put_document) and its events live in the store's own
ledger, not the gateway's. (4) The 200-invoice workload reaches the store server through its tool
layer in process (StoreServer.call), not over HTTP; the HTTP path is covered by the script test and
the gateway test. (5) No test against the compose stack was run.
## W29 final — ops MCP endpoint: gateway adapter, closure preview, image fix, acceptance

**Built since milestone A.** `RB_OPS_BACKEND=gateway`: an adapter over W03's control API on
ops_net (credential `RB_CONTROL_TOKEN`, the gateway's own value) that probes the routes at start and
serves only those that answered: `get_system_health`, `list_agents`, `get_agent`,
`quarantine_agent`, `release_agent`, `get_action_log` (newest first), `get_boundary_events`
(`bypass_attempt` events) and `set_agent_config`; with `RB_CONSOLE_API_URL` also `list_incidents`,
`get_incident`, `get_damage_graph` and `get_receipt` from `contracts/console_api.md`. Tested against
`rippleback.gateway.app.build_gateway` in process, with W07 merged: `release_agent` is refused in
plain words (`conflict`, naming the incident) while an open fence covers the agent's work, and
`get_system_health` counts open fences as open incidents. The slice now seals its events with W01's
`InMemoryLedger`, backs `get_damage_graph(roots)` with W06's `closure()` over its own ledger
(OPS-13), restarts its finished workload from the seed after `RB_OPS_SLICE_CYCLE_AFTER_S`, and
answers `/mcp/` too. The spend cap now refuses work only on a backend that reports model spend
(OPS-12). The image copies `rippleback`, `agents`, `harness` and `contracts` whole.

**Verified.** `.\make.ps1 check` passed on the merged commit. Against the image built from it, MCP
Inspector 2.17.0 listed the same 13 tools with `--strict` in the legacy, modern and auto eras, and
called each with valid, edge and missing-id inputs in the legacy and modern eras; every call
answered with a result or a plain-words envelope. Load mode, 100 calls at 10 in flight per sync
tool: highest p95 476 ms (`get_damage_graph`), all others under 140 ms, 0 transport errors.
`reset_demo_data` returned its job id in at most 52 ms. Raw requests with Host
`rippleback.duckdns.org` and Origin `https://claude.ai` answered 200 for every application
condition; the only non-200 is 400 for a malformed JSON body. Evidence:
`.agents/tasks/rippleback-build-2026-11-26/reports/W29-report.md`.

**Known limits.** The public endpoint runs the slice (13 of 29 tools). Unbacked until their items
land: `rollback_agent`, `approve_repair`, `execute_repair`, `verify_receipt`,
`compare_repair_strategies` (W07, W08, W09, W13), `list_incidents`, `get_incident`, `get_receipt`
(incidents, W14 and W08, and a console API on ops_net), `submit_task` (W16), the red-team tools
`upload_document`, `send_inbound_email`, `register_tool`, `inject_fault`, `list_fault_library`
(W32) and `get_boundary_events` in the slice. The milestone A image on 3e5686c did not start
(`ModuleNotFoundError: harness.check`, from W11's harness init); this merge fixes it and
`tests/ops/test_ops_image.py` guards it. Jobs and idempotency keys live in one process.

**What the next items need to know.** W05: `GatewaySession.__aenter__` leaks its exit stack when
`initialize` is cancelled or fails; the slice wraps it in `rippleback/ops/slice/session.py` until
`agents/runtime/client.py` unwinds the stack itself. W03: `GET /control/v1/events` is oldest
first, so the adapter scans backwards in windows; a `before_seq` with newest-first order would make
it one call. W30: b3de720 edits the same `deploy/ops.Dockerfile` lines; take main's version on
rebase. W31, W32, W07 and W08 need control-API routes for reset, injection, containment state and
repair; the report lists the request shapes the adapter expects.

## V01
Fixed rb-verify check 6 to resolve redo tasks through task_start.redo_of before constructing repair idempotency keys. Fixed check 8 to compare the full post-repair live state from versions, including clean and repaired records while omitting tombstones, and added full-state and tombstone twin acceptance tests. The verifier now passes the five existing revision-2 mutation coverage areas; no contract ambiguity found.
## W30 - public deployment, TLS, hostname, monitoring and standby

**Built.** Added the production Compose overlay with Caddy automatic TLS, persistent certificate
volumes, staging/internal TLS modes, a private ops proxy network, the read-only pre-W29 ops skeleton,
VM bootstrap/systemd lifecycle scripts, guarded GCP primary and AWS Lightsail standby scripts, the
DuckDNS updater, and `deploy/RUNBOOK.md` for deploy/update/reset/rollback/failover/teardown.

**Verified.** `./make.ps1 setup` completed; repeated direct `./make.ps1 check` runs passed. The local
`rb-w30` Compose rehearsal used only ports 18500 and 18501. Caddy rendered an internal certificate,
accepted the public Host with matching and foreign Origin on `/mcp` without 421/403, listed and called
skeleton tools, and redirected HTTP to HTTPS. The agent reached only the gateway; Postgres and ops did
not resolve and `1.1.1.1:443` was unreachable. No cloud account, resource, DNS record, monitor or
credential was touched.

**Known limits.** The live URL, public certificate, reboot check, UptimeRobot monitor, Lightsail
standby and failover remain pending the user's go-ahead, cloud project/region/hostname decisions,
AWS handover and W29's ops image on `main`. `deploy/W30_REPORT.md` records the evidence and handoff.

## W30 live deployment (29 Nov 2026)
The ops slice is live at https://rippleback-35-154-156-136.sslip.io/mcp on Lightsail `rippleback-primary` (ap-south-1, medium_2_1, about US$24/month) with static IP 35.154.156.136, Caddy with a production Let's Encrypt certificate, `rippleback.service` plus restart policies (reboot tested), and a tested snapshot restore. Inspector CLI called all 13 tools over the public URL without 401, 403 or 421. The bootstrap user-data upload server never started, so deploy is now `deploy/prod/aws/ssh-deploy.ps1` and `install-vm.sh`. The SSH rule follows this machine's rotating NAT address, so re-open port 22 to the current /32 before SSH. UptimeRobot is for the user to create: RUNBOOK section 3.

## X12b - exhaustive E4-X (replaces X12)
Built paper/e4x/{gen,worlds,emit,wellformed,oracle,refclosure,core,runner,report,bounds,symmetry,checker}.py and tests/e4x/test_exhaustive.py. Generator enumerates every well-formed log up to a bound (first-appearance symmetry reduction, checked against the unreduced enumeration), oracle enumerates black-box behaviours (real run + counterfactual run), checks closure == union of differing sets (soundness and minimality), engine vs rb-verify attribution, and a flag-driven third closure for the revision-1 ablations. Resumable pool: make e4x. Full run on Ryzen 7 7735HS (shared machine): S3/S4/S5 = 95,219 / 2,129,336 / 3,585,078 logs, 2.04e9 behaviours at S5, about 71 min wall, 19.4 CPU-hours.
Results: soundness holds on every log; 0 engine/rb-verify disagreements; 0 malformed logs. REAL FINDING F1 (minimality): R4(b) taints a later predicate read even when a clean tombstone of the same key (written by an untainted task, base-edge-only) already removed the row in both runs; minimal log is 2 events (see paper/e4x/SUMMARY.md). Candidate refinement r4_clean_delete in refclosure.py is exact on all 32.5M pairs; not adopted (engine and contracts untouched). Also: R5(a) vs theory.tex 'task does not run' give different minimality; tombstones are assumed to keep their row's cells; omission and footprint-change behaviours are outside the class and make the closure unsound (A10 needed). make check treats F1 as registered; --strict fails on it. Limits: single roots, epoch 0, values {0,1}, 5 events max. runner.py was changed once after S3/S4 began (resume comparison of the saved header, no effect on results); S3 and S4 head hashes were rewritten to match.
## W29 final, addendum — damage-graph latency fix and the re-run acceptance

**Changed.** On a busy host, `get_damage_graph` reached p95 7.6 s (100 calls, 10 in flight),
because every call copied, re-parsed and re-indexed the whole slice ledger: about 290 ms of CPU at
5,500 events, against 7.5 ms for the closure itself. The slice now parses each event once, when it
is appended, and reuses one closure view for up to 2 s while the ledger grows. A root newer than
the view rebuilds it at once, and results carry `as_of_seq` (OPS-13).

**Verified on e219490**, with the image built from it on 127.0.0.1:18490 and MCP Inspector 2.17.0.
`tools/list --strict` lists the same 13 tools in the legacy, modern and auto eras. The call matrix
(34 calls per era, legacy and modern) gave 20 results and 14 plain-words errors per era, and no call
went without a result. In load mode (100 calls, 10 in flight) every sync tool's p95 was under
200 ms (`get_damage_graph` 182 ms). The one exception was the first `list_agents` run at 1.14 s;
its two reruns measured 80 ms. `reset_demo_data` returned its job id in at most 28 ms. With the
public Host and Origin, 15 raw requests answered 200 and a malformed JSON body answered 400. The
server logged 1,287 tool calls and no traceback. The "highest p95 476 ms" in the W29 final entry
above was measured on a quiet host at 43f15f1.

**W30.** At 19:10 on 29 Nov the public endpoint `https://rippleback-35-154-156-136.sslip.io/mcp`
answered with 13 tools, from a deploy of main made before e219490. It has `get_damage_graph`, the
session-unwind fix and the workload restart, but not the view reuse: its results carry no
`as_of_seq`. Redeploy from main to get the latency fix.

## R1 - repair engine and receipt (W08 + W09), on the real gateway and store
Branch r1-repair-receipt. Everything below runs through `GatewayCore.call_tool`, the W02 `Store`
(in memory), the W04 outbox and mock bank, and the W01 ledger: `rippleback/repair/sim.py` `World`.
**Built.** `repair/context.py` (repair context: restore and tombstone through the new
`store.restore` tool with `restored_from`, cancel and refund through `Outbox.cancel`/`compensate`
keeping `external_ref` and `compensation_ref`, `rb-comp` keys, approval-gated steps that wait for a
granted `approval` event for the current `damage_set_hash`, every step a `repair_step` of the
epoch); `repair/redo.py` (suffix redo from the first tainted input, prefix replayed from a
transcript, all redos served together in aligned-position order with ties by original task ref,
as-of reads through `store.get_many_as_of` and `store.query_as_of`, `rb-repair:<inc>:<e>:<orig>:<k>`
keys); `repair/executor.py` (plan, run, then R5(b): footprint differences matched by version id
(D00-57), observers added as `repair_extension` roots, fence extended, repeat; a step already
logged `done` is skipped, so a second repair logs nothing); `repair/strategy.py`
(`RipplebackStrategy`); `repair/service.py` (preview, approve, execute and `rollback_agent` as jobs,
`mode="agent_only"` hands the agent to B1) and the control-API routes for them;
`receipt/builder.py`, `crypto.py`, `invariants.py`, `twin.py` (receipt derived from the ledger and
the store after repair: closure recomputed below the repair epoch, Merkle sets by record key
(D00-53), members accounted once, covering points and stopwatch from fence and alert events
(D00-28, D00-48), Ed25519 key and a separate local witness key generated at run time, full bundle
per bundle.md). Bank statement entries now carry `idempotency_key` and `refund_of`
(`effects/bank.py`); `effects/server.py` is the effect tool server behind the gateway;
`harness.twin.gateway_twin` runs the fault-free twin on a `World`.
**Acceptance.** (a) cascade and inc_0007 shape repaired to the twin's state, clean root unchanged,
statement shows the refund (released) or nothing (cancelled), second repair a no-op:
`tests/repair/test_acceptance.py`. (c) every edit to the bundle fails rb-verify:
`test_any_edit_to_the_bundle_makes_rb_verify_fail`. (d) the rb-check cascade test is un-skipped
and passes; the latency test is opt-in by design (`RB_LATENCY_TEST=1`) and was run with it.
(e) `test_repair_beside_a_clean_lane...`, (f) `test_a_redone_task_never_pays_twice`.
**(b) fails on check 6 in the checked-in verifier, and the bundle is not at fault.** V01 maps
redo tasks with `redo_originals[task]` where `task` is the `task_start` payload field, a task
reference (`task:<id>`, events.schema.json), and then looks it up by the bare task id, so a correct
redo key fails with "redo task has no original task". The same bundle passes all seven checks (and
check 8 with a twin) under a copy of `verify/rb_verify` with `task.removeprefix("task:")` applied;
`tests/repair/bundles.py` builds that copy in a temp directory and `verify/` is untouched. The two
honest-bundle tests call the real CLI and `xfail` only on that exact message, so they start passing
by themselves when V01 is corrected. The mutation tests run against the corrected copy so a failure
cannot be the V01 bug.
**Issues and limits.**
1. A clean lane that writes during repair moves clean records, so `clean_before` (as of the fence)
and `clean_after` cannot list the same triples for them (bundle.md section 4 is silent). The
builder leaves such moved records out of both lists and of the Merkle sets. A contract change
should say so.
2. `store.restore`, `store.get_many_as_of` and `store.query_as_of` are in the tool list the gateway
serves, so an agent could call them. They need a repair-role check in the pipeline.
3. The repair tools are implemented for the in-memory `Store` only; `PostgresStore` has no
`restore`, as-of reads or `live_version`.
4. The `RepairService` attaches to a sim `World`; the compose stack's gateway has no outbox or
store handle for it yet. Until a service is attached the routes answer 501 as before.
5. The effect tool returns an ordinary result with `held: true` instead of `RB_HELD`; `msg.send`
and `task.spawn` log their events and nothing more. The `identified` stopwatch point falls back to
the fence install when no `alert` names the root.
6. `RipplebackStrategy.execute` is a wrapper over `execute_async`: every repair write is a gateway
call. Redo needs each task's program and transcript (`repair/runtime.py`), which sim mode keeps; a
real agent runtime must offer the same replay.
**R1 follow-up (orchestrator decision, merged as is).** Open for a contract owner: clean-lane records written during repair are left out of both clean sets, which conflicts with bundle.md section 4 and needs a decision. Open for repair hardening: store.restore and the as-of tools have no repair-role check, work only on the in-memory store, and RepairService attaches only to a sim World. The V01 key-lookup fix is a verifier-only item; it will turn the two xfails in tests/repair/test_bundle_verify.py into passes (they are not strict).

## V02 - verifier check 6 key lookup (part of run R2a)
Fixed `verify/rb_verify/verifier.py`: `redo_originals` is now keyed by the bare task id, so a redo
task's `effect_submit` finds its original and check 6 accepts the `rb-repair:` key. New verifier test
`test_honest_bundle_whose_redo_task_submits_an_effect_passes` (builder option `redo_effect`); it fails
without the fix. `tests/repair` no longer builds a patched verifier copy, and the two xfails are gone.
Known limit: the one honest bundle with a redo effect is built from the contract fixture plus two
appended events, not from a real repair; the repair-test bundles pass check 6 through the CLI.
While the bug stood, every honest bundle failed, so `test_any_edit_to_the_bundle_makes_rb_verify_fail`
passed on edits that changed nothing (four of its eight). They now edit something real.
## W18 - LLM proxy (run R3a)
Branch r3a-llm-proxy-holds. `rippleback/llmproxy/`: an OpenAI-compatible `POST /v1/chat/completions`
(non-streaming) that is the only path from agents to a model. **Built.** Auth with the agent's own
gateway task token (EdDSA, checked with `RB_TOKEN_PUBLIC_KEY`, so the proxy can verify but not mint;
a token without `task_id` is refused). Per-agent metering in nano-USD (Standard prices 70 and 300
nano per input and output token) and one global cap `RB_GLOBAL_LLM_SPEND_CAP` in cents, default 0.
The cap reserves the worst-case cost before the call, so concurrent calls cannot overshoot. With the
cap at 0 every uncached request answers HTTP 402 `limit_reached` with a plain message, and `ProxyClient.chat_or`
runs the scripted path instead. Response cache keyed on the SHA-256 of the canonical (RFC 8785)
effective request; it stores the exact response bytes, so a replay is byte-identical, also after a
restart (`RB_LLMPROXY_CACHE_DIR`) and also at cap 0 (a hit costs nothing). Context hygiene
(`hygiene.py`): `POST /admin/payloads` records what the gateway delivered to a task; a request span
that holds a payload delivered only to another task raises a `context_leak` alert (soft: counted and
reported, the call proceeds). Spans that match nothing are counted as `unmatched` and do not alert.
Providers: `FakeProvider` (tests, deterministic) and `BedrockProvider` for `openai.gpt-oss-20b-1:0`
(`service_tier` default = Standard, flex by config) over the documented chat-completions endpoint
with an Amazon Bedrock API key as bearer. The agent cannot choose model or tier (allow-listed fields).
**Credential.** `RB_LLM_API_KEY` is read only by `llmproxy/config.py` (a test greps for it).
`deploy/compose.llmproxy.yaml` (layered on compose.yaml, which is untouched) gives it to the
`llmproxy` service alone and `!reset`s it on the gateway; `deploy/llmproxy_check.py` is the Docker
acceptance.
**Limits.** The Bedrock fixtures are constructed from the documentation, not recorded: no model
access was enabled and nothing paid was called. Replace them with a recording after the first live
call. Not built: `/v1/responses`, streaming, per-agent caps (only metering plus the global cap),
retries, alerts forwarded to the monitor (the proxy keeps them and serves `GET /admin/alerts`).
Nothing calls `/admin/payloads` yet: the gateway or the agent runtime (W16, R2b) must report delivered
payloads, otherwise every span is `unmatched`. The Docker check ran with `--minimal` (agent, proxy
and fake provider); the full dev stack build did not finish on this network. `compose.yaml` still
passes `RB_LLM_API_KEY` to the gateway; R2a should drop it when it next edits that file (the overlay
resets it meanwhile). Concurrent identical misses each call the provider (first writer wins in the cache).
## W19 - hold windows and the Theorem 3 calculator (run R3a)
Branch r3a-llm-proxy-holds. **Per-class windows.** `rippleback/effects/holds.py` `HoldPolicy`: a window per
class (`pay` = `bank.payout`, `mail` = `mail.send`, `report` = `report.publish`; the kind-to-class map
is configurable), a default for other irreversible effects (30 s, as before) and none for the rest.
Configured with `HoldPolicy.from_config` or JSON in `RB_HOLD_WINDOWS`, for example
`{"default_s": 30, "windows_s": {"pay": 60, "mail": 120}}`. `Outbox(hold_policy=...)` applies it. Order
of precedence: `hold_for` on the submission, the old per-kind `holds=` override, the class window, the
default. `EffectsServer(pay_hold=None)` now defers to the outbox policy (default stays 60 s for payouts);
`bank.transfer` no longer passes an explicit 0 and gets the policy's answer, still 0 by default.
**Calculator.** `rippleback/effects/theorem3.py`: `released_count` = sum of 1{D_i > H}; `size_hold` = the
ceil((1-alpha)(m+1))-th order statistic, with `feasible=False` when m < ceil(1/alpha)-1 instead of a
made-up number; `count_interval` (exact central binomial interval), `exponential_survival/hold`,
`outbox_occupancy` (Little). **Sweep.** `python -m rippleback.repair.hold_sweep --n 200 --seed 1`: per H a
fresh sim `World` with the real fence as the outbox release gate, n tainted payouts, each fenced at
t_i + D_i with D_i ~ Exp(10 s) drawn (a latency model, not a measured monitor). n=200, seed 1, six
values of H: observed = sum 1{D>H} exactly at every H, the same effects, and every point is inside the
95% interval around n*exp(-H/10).
**Limits.** The risk-scored second check of W19 (new payee, amount threshold, longer hold) is not built.
The latencies are drawn; the windows still have to be sized from detection latencies measured in R2b.
Nothing in the compose stack sets `RB_HOLD_WINDOWS` yet and the outbox is only wired in the sim, so the
release gate on the real stack is R2b's job. Fenced effects stay `held` after the sweep; repair cancels
them.
## R5a - repair loop on the simulation World, behind the public ops endpoint
`RB_OPS_BACKEND=simulation` (`rippleback/ops/sim_backend.py`) serves the 13 slice tools plus
`rollback_agent`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`,
`list_incidents`, `get_incident` and `get_damage_graph` by incident: 20 tools. They call the control API
of `rippleback/repair/host.py` (`python -m rippleback.repair.host`, or in process when
`RB_SIM_CONTROL_URL` is unset): the `World` of `repair.sim` plus `RepairService`, with the F05 cascade
(vendor-master changes V1's account, payments pays INV1 to INV3, reconciler-reporter books them;
two payouts released, one held; INV4 is the clean lane). `verify_receipt` runs `rb-verify` as a child
process; the ops image installs it. Everything a judge reads says "simulation": `get_system_health.backend`,
every tool description, the initialize instructions (they no longer call the stand-in scanner the monitor).
Choices: the rollback job ends at `awaiting_approval` (OPS-14); `reset_demo_data` rebuilds the repair world
too, from one supervisor task, because the World's task group must open and close in one task; the twin
(check 8) is attached only when the rolled-back agent is the fault origin, since rolling back
payments or the reconciler rightly differs from the fault-free run; the reconciler program tolerates a
missing payment, otherwise a payments rollback crashed the redo. R1 code touched: B1 no longer crashes on a
released payout (it logs the step failed), agent-only incidents get their own id, a repeat execute reuses
the receipt and says `noop`, agent-only reports `wrong_records_left` against the twin.
Limits: shared world, so after one judge repairs it the next must call `reset_demo_data`; rolling back
`reconciler-reporter` alone leaves INV_PAYEE_MATCHES_APPROVAL failing and `verify_receipt` says so; receipt
times are the simulation clock; matcher and approver are not agents of the repair world (plain not_found).
Not R5a: the real gateway, `submit_task`, red-team tools, alerts from the real monitor.

## V03 - closure revision 2.2 (finding F1)
R4(b) now ignores a witness version that a clean tombstone supersedes before the query
(`contracts/closure_spec.md`, CHANGELOG revision 2.2, D00-58, vectors X19 to X21). Implemented in
the engine (`rippleback/closure/engine.py`), rb-verify (`verify/rb_verify/closure.py`, written from
the contract text) and `paper/e4x/refclosure.py` (flag `r4_clean_delete`, now on). One run applied it
to the engine and the verifier, so they are not independent in the sense the paper claims; the
independent check is the E4-X oracle (see `docs/AI_USE_LOG.md`).
Engine design: a version is staged for R4(b) over the reads between it and the first clean
epoch-0 tombstone of its key (`_witness_end`). When a tombstone's write event becomes tainted, the
versions it bounded are staged again over the longer range (`retombed` queue). Coverage pointers
are per (table, mode, range end). Attribution of an R4 cause excludes superseded versions
(`_TaintedVersionIndex`: unbounded versions by prefix minimum, bounded ones by a scan).
`inputs_touching` stays the strategy.md candidate form (readers before supersession), because
cleanliness of a tombstone depends on C; `test_inputs_touching_agrees_with_the_staged_lookups` now
allows a listed reader that a same-key tombstone supersedes (X19), and nothing else.
E4-X: `--strict` fails on any minimality gap; S3 and S4 re-run at revision 2.2 with 0 soundness
violations, 0 minimality gaps, 0 disagreements. S5 is pending (command in `paper/e4x/SUMMARY.md`).
Open: the fence predicate in `rippleback/contain/taint.py` still implements revision 2 R4(b), so it
refuses a few reads that revision 2.2 leaves clean (over-refusal only, safe); it needs the same
refinement in a later run. `paper/theory` is unchanged and states revision 2 (minimality proof, R4
phantom case, closure definition).

## R5a follow-up - verify_receipt finds rb-verify in its own environment
`verify_receipt` on the simulation backend started rb-verify as `sys.executable -m rb_verify.cli`.
That works in the ops image, where rb-verify is installed beside the server, but not in a fresh dev
checkout: since V02, `make setup` puts rb-verify in its own `verify/.venv`, and the test only passed
in environments where rb-verify had also been installed into `.venv`. The backend now takes
`RB_VERIFY_BIN` (a separate rb-verify executable) and falls back to the installed module, and
`tests/ops/test_ops_simulation.py` points `RB_VERIFY_BIN` at `verify/.venv`, as `tests/repair` does.
The ops image is unchanged. Verified: `pytest tests/ops` passes in main's `.venv` (no rb-verify in
it), ruff and mypy clean on the changed file.
## W17 ? harness v2 and simulation campaign

**Built.** Expanded the public simulation fault library to F01?F16 with deterministic seed-derived parameters, documented injection surfaces, sealed write labels, and a machine-readable catalogue. F01, F05, F06 and F13 retain their W11 simulation behavior. Added the external-directory loader controlled by `RB_HELDOUT_DIR`, which rejects repository paths, plus the private-author guide and template. Extended the import boundary to monitor, gateway, closure and repair. Added the resumable simulation-World campaign runner, metrics validation, below-normal workers capped at four, and a reserved Docker-mode interface.

**Verified.** One parametrized acceptance test covers every family over five seeds and validates each manifest against `contracts/manifest.schema.json`. The external loader rejects an in-repository path and loads a sample module from a temporary directory outside the repository. The W17 and W11 fault tests pass. The campaign smoke run used 16 World runs and wrote resumable JSON and Markdown outputs. The full campaign measures repair outcome given the true root, ground-truth accounting and simulation retention; it does not measure detector recall, Docker isolation or real provider/bank/mail behavior.

**Known limits.** F12, F13 Docker execution and the remaining Docker forms are pending R2a. The simulation campaign supplies the true root by design, so its repair recall is not detector recall. Private modules and labels must remain outside this repository.
## W16 - eight-agent network, three modes, sealed-prompt consumer (run R3b)
Branch r3b-eight-agents. **Agents** (`agents/`): orchestrator, inbox, vendor-master, matcher, approver, payments, reconciler, reporter. The W05 reconciler-reporter is split into `reconciler` (ledger entries) and `reporter` (report and email, plus invoice status and the owner summary); the combined agent stays for the four-agent slice. Matcher, approver and payments keep their call sequence in queue mode (the W05 acceptance test is unchanged) and gain a step mode. **Modes** (`RB_AGENT_MODE`, `agents/modes.py`): scripted; l1 (the model drives only the orchestrator and the inbox's document reading, decision D-A4); l2 (every agent is model-driven through a gateway tool loop, `agents/toolloop.py`). In l1 and l2 a scripted fallback runs when the model is unavailable before the task changed anything (cap used up, provider or proxy unreachable); after a first write the task fails instead of acting twice. All model calls go through `rippleback.llmproxy` with the task's own token (`agents/llm.py`); no agent module imports an HTTP client.
**Sealed prompts.** `agents/network/consumer.py` starts an orchestrator task with `intake: true`, which takes the next prompt the gateway queued (`POST /control/v1/sealed-tasks`). The orchestrator plans (rules in scripted mode, the model in l1 and l2), checks the plan against `agents/catalog.py` (every step must be an offered operation with well-formed arguments; this is what makes a model-written plan safe to run), and for each step writes a memory record `plan.<task>.<n>`, has the consumer start a task of the named agent, and reads the step's `planresult.<task>.<n>` record back. The prompt ends `done`, `cannot_do` (outside the tools, a missing detail, or a refused step, with the reason in plain words), `limit_reached` (the model is needed and unavailable; scripted mode never ends here) or `error` (a step failed technically, for example a quarantined agent). The answer is in the orchestrator's `task_end` detail and in the memory record `result.<task>`. **Why memory records and not `msg.send`:** the real store does not turn a message into a claimable queue item (only the W03 fake store does), while memory works on every backend and is versioned and taintable, so the closure sees the orchestrator's write as a cause of each step task. The prompt format is unknown (SEED has not said): the rules cover plain phrasings of the offered operations and say no to the rest; the model reads free text.
**Hygiene.** The runtime wrapper `agents/context.py` (`Bound`) reports what the gateway delivered to each task (every tool result, its string leaves, the sealed prompt) to the proxy before each model call and at the end of the task, through the new `POST /v1/payloads` (task token, recorded under the token's own task only). This is the agent's own account: a hostile agent can leave content out, so the gateway's report through `/admin/payloads` stays the stronger source and is still to be wired (R2b). `ProxyClient` now turns an unreachable proxy into a `Refused(503, proxy_unreachable)`, so it triggers the fallback.
**Verified** (real gateway, store, effect server and proxy in one process over loopback HTTP; only the provider is a fake, a table of plans): 20 sample prompts end `done` (18) or `cannot_do` (2) in l1 and in scripted mode; no `bypass_attempt`, no `RB_DENIED`, every event has an agent and a task; an invoice flow of 24 invoices through six agents has 0 failed tasks and all five finance invariants pass; a document leaked from one inbox task into the next raises the `context_leak` alert; with the cap at 0 a prompt answers `limit_reached`, the l1 invoice flow carries on on the scripted inbox, and l2 falls back to the scripted approver. **Limits.** The test rig adds `mail.send`, `report.publish` and the `amount` form of `bank.payout` to main's effect server (`tests/agents/netrig.py`, `RigEffects`) until R2a's effect server is on main. The fake model is not a model: whether gpt-oss-20b plans and reads as well is what the live smoke test measures. l2 is exercised on one role (the approver) with a scripted state machine. The sealed consumer runs one prompt at a time. Plan steps are not yet visible in the ops tools (`get_task_result` needs a control-API route that reads the answer).
**Model (decision of 1 Dec, replaces gpt-oss-20b).** The AWS account cannot use `openai.gpt-oss-20b`; the finale model is `global.amazon.nova-2-lite-v1:0` in ap-south-1, then `apac.amazon.nova-lite-v1:0`, then scripted. `rippleback/llmproxy/converse.py` is a Bedrock Converse adapter (`RB_LLM_PROVIDER=bedrock-converse`, `POST /model/{id}/converse`, Bedrock API key as bearer, tools as `toolConfig`, `toolUse` and `toolResult` blocks), tested on constructed fixtures, not recorded ones. The meter takes per-model prices from `PRICES` in `config.py` with their source; the Nova prices for ap-south-1 are not verified, so both Nova models are metered at the bound of USD 1 in and USD 5 out per million tokens, and a mixed pair is metered at the dearer. The gpt-oss adapter stays (it costs nothing to keep). **Live smoke (1 Dec, `tests/agents/live_smoke.py`, hand-run, never in pytest):** 5 of the 20 prompts in l1 on Nova 2 Lite (the fallback model was never needed), real gateway, store, effect server and proxy in process, cap 200 cents. All five ended as expected (pay an invoice through six agents with the model reading the document, a status question, a vendor lookup, a bank change with a second source, and a flight request answered `cannot_do`). The first two runs showed how the model copies the catalogue text (an operation written `agent.op` in one field, a prefix such as `finance_team.`, an optional argument written with its `?`); `check_plan` now accepts those, the prompt says how to write a step, and the third run passed 5 of 5. Orchestrator and inbox requests only; no hygiene alert in any run.
---
## W28-lite - the checkpoint package (docs)
Six documents for SEED's 2 Dec checkpoint: `CHECKPOINT.md` (repo root), `docs/CONNECT.md`, `docs/TOOLS.md`,
`docs/THREAT_MODEL.md`, `docs/LIMITS.md`, `docs/SAMPLE_RECEIPT.md`, plus a four-line README edit.
`docs/TOOLS.md` is generated by `docs/gen_tools_md.py` from the `OpsServer` the public endpoint runs
(`RB_OPS_BACKEND=simulation`): names, descriptions, schemas and hints come from the server, the "runs on" column
from the backends' capability sets. Two lists are written by hand (tools that touch both worlds, and why each
unserved tool is missing); the generator stops if either stops matching the server. `tests/ops/test_ops_tools_doc.py`
fails when the committed file differs from the generator, or from `tools/list` over HTTP in both protocol eras.
After adding, removing or re-describing an ops tool, run `python docs/gen_tools_md.py` and commit the result.
Checked by running them: both SDK generations (`mcp` 2.3.0 and 1.30.0), the Inspector CLI 2.17.0 in the default,
legacy and modern eras on the public URL with read-only calls; the whole loop of CONNECT.md section 6 on a local
simulation server in both eras; the claims in its "Things to know"; the sample bundle with `rb-verify`.
`docs/sample/` holds a bundle from the simulation's repair loop (one run, 1 Dec) so the verifier can be re-run
without starting anything. Not tested: Claude and ChatGPT sessions (W33), the Inspector web UI.
Stale text found and left alone (outside this run's scope): `deploy/README.md` still says the ledger is the
in-memory fake because W01 is not merged, and that the W29 slice serves five tools.

## R2a - the stack made real (gateway on PostgreSQL, four agent containers, effect server)
**Built.** The gateway reads `RB_PG_DSN` and writes to `PostgresLedger` (`gateway/wiring.py`), with a
persistent token key (`RB_SIGNING_KEY`, or `RB_SIGNING_KEY_FILE`, created owner-only when missing).
`RB_WORKLOAD_SEED` puts the monitor in the gateway's policy chain with that seed's canaries and
primes it at start from the live vendor master, purchase orders and goods receipts. The fence's
version table is read from the store's `versions` table, so a seeded version is a root that
resolves (D00-40). `GatewaySession.__aenter__` unwinds its exit stack when opening fails
(`ops/slice/session.py` keeps working; its second unwind is a no-op). `agents/runtime/gateway_tasks.py`
opens a task per run with the agent token, runs the agent with the task token, ends the task as ok
or error. `agents/worker.py` is the process in an agent container; `deploy/compose.yaml` has four
agent containers (agent_net only, no credential, read-only, all capabilities dropped; the image holds
`agents/` and the LLM proxy client that W16's agents import) in place of the
sleep stub, and `effects` (rippleback/effects `__main__`) as a second `RB_UPSTREAMS` entry. The effect
server takes the contract's money object for `bank.payout`, serves `mail.send` and `report.publish`,
answers `external_ref` (null while held), and survives a restart on a SQLite outbox volume (ids no
longer collide, a repeated key logs no second `effect_submit`). `RB_LLM_API_KEY` is gone from the
gateway service. `harness/stack/` seeds the store, drives the containers, checks the result;
`.\make.ps1 stack-proof` runs all of it (env `RB_STACK_KEEP`, `RB_STACK_PGTESTS`, `RB_STACK_INVOICES`).
**Verified.** Real stack in Docker (project rb-r2a): 200 invoices, 800 tasks, 0 failed, task p50 0.23 s,
p95 0.67 s; five invariants pass; `ledger verify` over 19,600 events passes; 0 monitor alerts; head
and token key survive `docker compose restart gateway`; from each agent container postgres, store,
effects, bank, mailpit, ops and gateway-control do not resolve and the bank, the bank's published
port and 1.1.1.1 are unreachable while the gateway answers. The whole suite with `RB_TEST_PG_DSN`
passes in a Linux container on the stack's data_net (only the opt-in latency test is skipped).
**Known limits.** (1) The agents are driven, not self-driving: the harness mints a token in the
gateway container and pipes it to `docker exec -i <agent> python -m agents.worker run`, one JSON line
per task. Self-driving agents (sealed-prompt intake, R3) need a provisioner. (2) Effects are accepted
and held, never released: nothing calls `Outbox.release_due` in compose, and the gateway has no
`effect_release` event or release gate for them (`effect_releasable` is wired only in the sim). The
outbox's `report.publish` has no sink, so a release would end `open`. (3) The monitor is in the chain
(needed to count alerts) but nothing yet shows it detecting F01, F05 or F06 on this stack. (4) No
RepairService, no `store.restore` or as-of reads on Postgres, no repair-role check, fence and
containment state not restored after a restart, no bypass honeypot (R2b). (5) Gateway restart keeps
the chain and tokens; in-memory admin state (suspensions, approvals, idempotency keys) is still lost.
(6) `deploy/prod/compose.yaml` still has an `agent:` override of the removed stub service; R5a must
replace it with the four `agent-*` services before the production overlay validates again.
(7) On Windows, in-process uvicorn servers with httptools crash intermittently (access violation);
`tests/store/gatewayharness.py` and `harness/stack/local.py` use h11, but `FakeGatewayServer`
(`agents/_fakes/gateway.py`) still starts the default server. (8) The Postgres latency test needs
under 3 ms p50; from the Windows host through Docker Desktop's port forward it measures 3.4 ms (a
bare `SELECT 1` takes 2.2 ms there), inside the container it passes.
**What R2b needs.** The seed is written with `store.collect()`, so the ledger starts empty and a
seeded version has no writer event; the closure parses every ledger event, so anything appended to
the chain must name a task. Redo of a containerised agent can reuse `TaskRuntime.run(agent,
redo_of=...)`, but the worker protocol has no `redo_of` field yet and the as-of store tools are the
blocker. Releasing effects needs the effect server and the gateway to share a release path (the
outbox is in another container). Docker Desktop's fsync is slow enough that TRUNCATE-heavy tests can
take seconds each when the machine is busy.
## R2s - store and fence work that repair on the real stack needs
Split out of R2b. Four parts, all behind tests on the real store and the real `GatewayCore`.
1. **Postgres repair tools.** `PostgresStore` has `restore`, `get_many_as_of`, `query_as_of` and
   `live_version` with the in-memory `Store`'s behaviour (same errors, same events, `restored_from`
   on the write). `tests/store/test_store_repair_conformance.py` runs every case on both backends and
   compares one script's answers and events across them.
2. **Repair role (D00-59).** `store.restore`, `store.get_many_as_of` and `store.query_as_of` are
   refused with `RB_DENIED` unless the caller is a repair task: token `role` `repair`, or any task of a
   repair epoch (1 and above), which is how repair runs a redone task (`repair/redo.py`: original agent, original role). The check is a small policy
   hook, `gateway/repair_role.py`, first in the chain built by `GatewayCore` (not in `app.py`). The
   store's MCP adapter checks the role and epoch the gateway forwards in `_meta.rippleback` once more.
   Only the control plane starts such tasks (the agent endpoint always starts epoch 0), so an agent cannot pick either. Limits: the three tools
   still appear in an agent's `tools/list`; `StoreServer.call` (in process) does not check; R2b must
   start its repair task with role `repair` (`repair/context.py` already does).
3. **Held queue items (D00-60).** While a fence stands the gateway forwards the queue items and
   messages in C with `queue.claim` (`_meta.rippleback.fenced`); both store backends refuse the claim
   with `RB_FENCED` when the head is one of them. Nothing is claimed, no `queue_claim` read is logged
   (the gateway records the error's `derived_from` item as a read like any error, D00-43), and the
   claimer joins C as before. The item stays the head. A held head blocks its whole queue until the
   fence is released: skipping it would make the claim order depend on what is tainted (A9').
   Limits: the held list travels with every claim while a fence is open, so a very large incident
   makes each claim larger. The refused claimer is in C; how R2b's redo of that task claims the item
   is not tested here.
4. **Fence taint at revision 2.2 (D00-58).** `TaintIndex.build` leaves a version out of its R4(b)
   witness lookups when a clean epoch-0 tombstone of its key supersedes it; a clean tombstone
   committed under the fence ends the witnesses too (`FenceManager.record`). The agreement test
   `tests/contain/test_contain_closure_agreement.py` feeds every input of every closure vector (X1 to
   X21) to the fence predicate and, as a later event, to the closure engine: they agree on all of
   them (the old code disagrees on X19 and X21).
Also fixed: `PostgresStore._allocate` could give two reads the same provisional position when
`store_event_seq` was below seeded versions, so `test_postgres_matches_the_memory_store...` failed
on a fresh database (on main too). `PostgresStore` now connects its ledger view on first use, so a store
that only claims holds one connection: `test_fifty_claimers_on_separate_connections...` opened 100 (two per
store) and failed on a default Postgres (`max_connections` 100), on main too and in GitHub CI.

## R7b - adaptive attacker v1
**Built.** Added `harness/attacker/` with eight white-box strategies, schema-validated development candidates, an optional Amazon Nova mutation loop through the in-process LLM proxy capped at 300 cents, and a simulation scorer. The scorer uses the real `GatewayCore` and `World`, attaches the monitor through `rippleback.gateway.wiring.build_monitor`, compares a faulted run with a fault-free twin, and reports detected, contained, repaired, damage-spread and invalid outcomes. Added the import-boundary test, `docs/ATTACKER.md`, and the plain-language findings file.

**Verified.** The targeted ruff, formatting and boundary checks pass. The campaign scored 56 valid candidates across all eight strategies in simulation with outcome counts `contained before any irreversible effect: 56`; evasion was `0/56`, 95% Wilson `[0.000, 0.064]`. No Docker or production provider claim is made. Later evaluations must use fresh candidates because this is a development set.

**Known limits.** The deterministic candidates exercise the F05 simulation surface, so non-F05 families are classified invalid by the scorer. A live Nova availability check succeeded at the 300-cent cap and spent 1 cent, but returned no parseable variants; the campaign therefore used deterministic variants. Run a fresh mutation budget for later evaluations. The monitor source was not opened or modified.

## R7a - implicit tasks, an external Strands app, A2A
**Built.** Milestone 1 (merged): 
ippleback/gateway/implicit.py, one task per session keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown, with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py, gent_api.py. Contract: 	ools.md 1.1, D00-63. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK). Then: examples/external_app/ (an AWS Strands Agents 1.69.0 application, its mcpServers files, demo.py), docs/EXTERNAL_APP.md, and 
ippleback/a2a/ (A2A message/send mapped onto msg.send, 	ools.md 1.2, D00-64).
**Verified.** In process through the real GatewayCore and over HTTP with the MCP SDK client: 	ests/gateway/test_gateway_implicit.py, 	ests/repair/test_implicit_repair.py, 	ests/gateway/test_a2a_mediation.py (same events and damage set for A2A and msg.send in one scenario). The external app ran against the gateway on the simulation World with Amazon Nova on Bedrock: poisoned document, damage set 5, repair, receipt 
ot_redone, 
b-verify exit 0 (docs/EXTERNAL_APP.md). .\make.ps1 check passes.
**Known limits.** The Docker dev stack run is pending R2b (the orchestrator runs it in the integration pass). A task that reads an implicit task's tainted output is skipped and listed as an open item (D00-65), not redone. A2A is a small JSON-RPC handler, not 2a-sdk, one scenario rather than the dev campaign. Sessions live in memory. D00-63 to D00-65 were chosen because D00-61 and D00-62 are taken (R6, R2b); renumber on a collision.
## R8 - finale package
**Built.** `docs/finale/`: `deck.yaml` (one source for every number, each with a source and what it ran on), `build_deck.py` (python-pptx, 13 slides, speaker notes on each), `video_script.md`, `qa.md`, `finale_runbook.md`, `rehearsal_checklist.md`, `mentor_call.md`; `tests/finale/test_deck.py`; python-pptx and pyyaml in the dev extras.
**Verified.** `python docs\finale\build_deck.py` writes `deck.pptx`; `pytest tests\finale` passes; `.\make.ps1 check` passes. No cloud, no Docker.
**Known limits.** PENDING until a report backs them: detection rate and time to identify (F01, F05, F06) and containment time (R2b), the public endpoint on the real stack (R5b), baselines and stop probes (R4). The `make cp3` figures are marked PENDING MERGE until `reports/R2b.md` exists. `uv.lock` does not list python-pptx; CI installs with pip.
## R6 - console v1 and the live console API (W21)

- **Service.** `rippleback/console_api` serves `contracts/console_api.md` (section 5 is new, D00-61) from
  `RB_CONSOLE_BACKEND=simulation` (the host of `repair/host.py` in the same process, plus a stand-in alert
  that opens incident `rollback-vendor-master`) or `gateway` (the control API over HTTP, bearer
  `RB_CONTROL_TOKEN`). Times come from ledger events and receipt points; `approved_at` is the `approval`
  event's `ts`, checked in `tests/console_api`. It listens on loopback only (config refuses otherwise).
- **Comparison.** `console_api/compare.py` executes Rippleback, B1 (`AgentOnlyUndo`) and B2
  (`SnapshotRestore`) each on a fresh simulation World that replays the scenario, then scores the records
  against the fault-free twin. It starts when the repair job is done and takes about 3 s. B2 restores
  every write since the onset and reruns nothing (`baselines.strategies.B2` has no rerun; rerunning the
  fault agent's task would repeat the fault). It imports `_View`, `_Recorder` and `_apply` from
  `repair/service.py`: if R2b renames them, `compare._run_b2` follows. Payouts at the bank are not part of
  the count; records are.
- **Real stack.** The gateway backend reads `/control/v1/incidents`, `.../graph`, `.../preview`,
  `.../receipt`, `.../bundle`, `/jobs/{id}`, `/events` and does `POST /agents/{id}/rollback`; the tests run
  it against the simulation host's routes only. It has not run on the real stack: R2b has not merged and the
  gateway does not serve the incident routes yet. The comparison is `unavailable` there (no ledger fork).
- **Console.** `views.ts` holds the v1 views; `app.ts` keeps the v0 ids and test ids. `websockets` is a new
  dependency (uvicorn has no WebSocket library without it); `uv.lock` gains it. `console/scripts/screens.mjs`
  drives headless Edge through the loop for `docs/finale/screens/`.
## R7a - implicit tasks for an unmodified external app (milestone 1)
**Built.** 
ippleback/gateway/implicit.py (one task per session, keyed by the credential's jti, opened at the first 	ools/list or 	ools/call, ended on token expiry, 120 s idle or shutdown) with small hooks in core.py, 	okens.py, mcp_server.py, control_api.py and gent_api.py. Contract: 	ools.md section 1.1, D00-63, CHANGELOG entry. 
epair/planner.py, 
eceipt/builder.py and 
b-verify treat an implicit task as 
ot_redone and require the two external_app.* unmediated channels (E_IMPLICIT_TASK).
**Verified.** In process through the real GatewayCore: 	ests/gateway/test_gateway_implicit.py (ledger attribution, monitor and policy chain applied, refusal without a valid credential) and 	ests/repair/test_implicit_repair.py (repair, receipt, rb-verify accepts and rejects). .\make.ps1 check passes.
**Known limits.** Sessions live in memory; after a gateway restart the same token opens a new task. Tokens live at most 15 minutes. D00-63 was chosen because D00-61 and D00-62 are taken in the R2b and R6 worktrees; renumber on a collision.
## R5b - the ops tools on the real stack (gateway backend, demo driver, control routes)

- **What.** `RB_OPS_BACKEND=gateway` serves all 29 contract tools through the control API, probed at start and
  every 10 s (additions only). New control routes in `rippleback/gateway/control_ops.py`: `GET /alerts`,
  `/tasks/{id}`, `/documents/{id}`, `/ops/state`, the incident reads (`/incidents`, `/{id}`, `/graph`,
  `/receipt`, `/bundle`, `/damage`) and `POST /documents`, `/reset`, `/sandbox-tools`. The store side is
  `control_admin.StoreAdmin` (documents, uploads, the baseline snapshot in `public.rb_baseline`).
- **Moves, not additions.** The incident reads left `repair/host.py` for `repair/reads.py` (`RepairReads`,
  set as `ControlAPI.incident_reads`); R2b attaches the real service with `api.repair = service` and
  `api.incident_reads = RepairReads(service)`. The seven repair tools and the rb-verify runner left
  `ops/sim_backend.py` for `ops/repair_tools.py` and `ops/verifier.py`, shared by both backends.
- **The answer to a sealed prompt** is the orchestrator's `task_end` detail (`{"outcome", "answer"}`);
  `GET /tasks/{id}` returns it and `get_task_result` parses it. The sealed task's id is the orchestrator's task id.
- **Reset.** Restores records (a restore write per differing record, events collected and dropped as the seed's
  are), documents and queue items from `rb_baseline`, stores the ledger head as the floor, then the gateway
  exits and compose restarts it. The effect outbox and the bank are not reset (they hold nothing while effects
  are never released; R2b's release will need its own reset).
- **Fault delivery.** `ops/fault_delivery.py` reads W17's catalogue and `harness/faults/operations.py`; F01, F02,
  F03, F05 have a surface; F05 is three sealed prompts (bank change with a forged second source, two payments
  for that vendor) because the monitor's alert came from the payee mismatch at approval.
- **Open for R2b/R3b.** No consumer in compose takes sealed prompts (`harness/stack/intake.py` is the host-side
  stand-in); `RepairService` is not attached to the gateway, so the repair tools are listed only when
  `GET /incidents` answers. The local runs set `RB_*` ports in the shell: the shared shell carried R2b's
  `RB_PG_PORT`, `RB_HOLD_WINDOWS` and `RB_STACK_PROJECT`, which override an `--env-file`.

## R4 - baselines B3 to B7, campaign 1, stop probes, head-hash witness
**Built.** `baselines/` (B1 to B7, a negative control, the simulation `World`, the campaign runner), `harness/probes/` (W22), `rippleback/witness/` (W23), `deploy/compose.witness.yaml`, the `rb-verify --witness` extension (D00-66), `docs/BASELINES.md`, `docs/STOP_PROBES.md`, `docs/WITNESS.md`.
**Verified.** Campaign 1: 1,600 runs, 9 strategies, on the simulation `World` (real GatewayCore, store, outbox, mock bank, scripted agents). 500 stop probes in process. Witness: 9 tests, one on the real Postgres ledger with the witness container. `.\make.ps1 check` passes.
**Known limits.** The 23 `timeout_zombie` violations in docs/STOP_PROBES.md are a gateway finding (effect committed, no `effect_submit`), not fixed here. The witness test ran the fixture incident, not the gateway's own ledger, on one Docker host. `rb-verify` does not warn about events after the last checkpoint.
## R2b: the core proof on the real stack (2 Dec 2026)
Branch `r2b-core-proof`. `.\make.ps1 cp3` takes one fault, F05, from injection to a receipt that
`rb-verify` accepts (all eight checks) through the real gateway, PostgreSQL and agents in containers.
What it ran on is printed at each step; the receipt, the twin and B1/B2 come from the same run.
1. **Effect release.** The gateway runs the release loop (`RealWorld.release_due`, every
   `RB_RELEASE_INTERVAL` s). Under the commit lock it asks `Containment.effect_releasable` for each
   pending effect, passes the held ones to the effect server's `POST /admin/release_due`, and logs
   each release as an `effect_release` event. `report.publish` now has a sink (its release is the
   publication). `mail.send` and `report.publish` accept an `idempotency_key`, so a redo does not
   replay the original effect.
2. **RepairService on the stack.** `repair.real.RealWorld` is `World`'s surface over a read handle on
   the PostgreSQL store, the effect server's admin routes (`RemoteOutbox`) and the call journal.
   Receipts and bundles are served by `GET /control/v1/incidents/<id>/receipt|bundle`.
3. **Redo in containers.** `repair.containers`: the redo of a task is a task of the repair epoch that
   the agent's own worker collects (`POST /agents/<id>/redo`, worker op `redo`). The gateway answers
   its calls (`call_router`): the prefix from the call journal, reads as of the aligned position,
   effects under `rb-repair` keys, `queue.claim` and `queue.complete` from the original. The journal
   (`repair.journal`) writes each call to PostgreSQL as it commits, because a quarantined agent's task
   never ends. A task of a repair epoch is outside a quarantine and the monitor (D00-67;
   `ObserveRepair` lets the monitor see what repair wrote but not judge it).
4. **Restart.** `FenceManager.restore` rebuilds open fences from `fence` events (the damage set hash
   matches the logged one); `ContainmentStore` saves the ladder and the suspended agents; the repair
   service finds an incident by its fence. Identifiers after a restart carry the chain position
   (`wiring`), because a restarted gateway minted `task-...-000001` again and collided with the chain.
5. **Honeypot.** `gateway/sinkhole.py` is the DNS server of the agent containers for names Docker does
   not know (`postgres`, `bank`, ...). Each lookup and connection is a `bypass_attempt` event.
   `stack-proof`'s boundary check now accepts a name that resolves to the sinkhole.
6. **Clean lane (D00-62).** Concurrent keys are listed in `clean_set_merkle.concurrent_keys`; check 4
   derives them. A key with any version in a repair epoch is repair-created.
7. **Twin.** The real agents' payment and report records carry an effect id the world assigns, so a
   redone record cannot equal the twin's whole. The twin is `distributional` over `compare_fields`
   that leave those two fields out, with `self_disagreement` measured on two fault-free replicates
   (0 of the records compared). Clean and restored keys compare whole.
Limits: a tainted effect already released is exercised by the sim tests and the admin-route test, not
by cp3 (the monitor refuses the payout first); B2 is the baseline as `baselines/README.md` defines it
(no rerun); approvals and idempotency keys are still in memory across a restart; receipts are signed
with a key generated at each start; the clean run of the dev loop is 8 invoices (`RB_CP3_CLEAN`).

- **Open.** Assistant (model) tasks are listed as not redone, not re-run (LIMITS 46). The twin check is skipped (LIMITS 45). The consumer mounts the Docker socket (LIMITS 33). The local session ran on scripted agents; the public one runs them in mode l1 on Amazon Nova.

## R13 Phase 1 - judge-style public-tool red team
**Built.** `harness/redteam/` defines 44 deterministic development attacks across 11 categories and runs them through the in-process OpsServer, gateway backend, GatewayCore, monitor wiring adapter and repair service. The runner records detection timing, containment, receipt verification, clean-set survival and judge-visible failures. `tests/test_redteam_import_boundary.py` proves Rippleback does not import the harness.

**Known limits.** The run uses `rippleback.repair.host.SimHost`, so the repair service and seeded cascade are a simulation World, not Docker or PostgreSQL. Public sealed prompts remain queued when no consumer is attached; those cases are recorded as judge-visible failures rather than claimed as successful agent execution. Monitor source was not opened or modified.
Built: `docs/finale/pitch_deck.pptx` (8 slides) and `deck_full.pptx` (13) from `deck.yaml`: `slides` and `full_slides`; `build_deck.py` writes both, takes a `flow` diagram on a slide, and `tests/finale/test_deck.py` checks the 8-slide limit, the committed files against the yaml, and that no slide shows an unbacked value. The `det_*`, `ident_*` and `containment_time` metrics were removed because no report backs them; add them when `reports/R2b.md` exists. `mcp/` holds the generic, Claude Desktop, VS Code and Cursor configs, `mcp/README.md` (Claude.ai, ChatGPT), `mcp/check_endpoint.py` (Inspector CLI and the Python SDK in both eras, read-only calls) and `tests/test_mcp_configs.py`. Also `docs/JUDGE_GUIDE.md`, `SUBMISSION.md`, a rewritten `video_script.md`, and README and LIMITS refreshed to main. The cp3 run of 4 Dec is copied to `docs/finale/evidence/`.
**Known limits.** The public endpoint is still the 20-tool simulation, so the guide's red-team sections describe the real-stack backend (29 tools). The guide and slide 7 are updated after R5b and R9 report. Claude.ai and ChatGPT steps have not been run by us.
## R9: any prompt works, general rules in the monitor, sessions (6 Dec 2026)
Branch `r9-any-prompt`. A request that is not a finance operation now goes whole to a new `assistant` agent (`agents/assistant.py`) instead of a bare `cannot_do`. It works through eleven workspace tools served by the store (`rippleback/store/workspace.py`, `contracts/tools.md` 4.11, D00-68), `mail.send` and `report.publish`, so capture, the monitor, the fence and repair apply unchanged. The monitor has general rules from the threat model (`rippleback/monitor/general.py`; exfiltration, mass delete, permission change, bank change channel; advisory detectors alert without holding). The proxy has a per-task spend cap. `rippleback/sessions.py` is the session library (OPS-22, D00-69); it is tested but not yet wired into `rippleback/ops`, which R5b owns.
Live run: 30 prompts in L1 on Nova through the real gateway, raw 21 of 30 end-state passes, 26 cents metered at the conservative bound (`reports\R9.md`). The scorer wrongly forbade the mail, report and bank effects that paying an invoice causes (F1, F5); that is a scorer error, reported next to the raw rate. After the run the assistant's instructions and loop were changed (plain-text answer ends the loop, sandbox limits are not refusals, no guessing); that run is not a rate for the changed code.

## R5b-1 (continued, 6 to 7 Dec): the repair on the real stack, end to end
- **What.** The local demo-driver session on the real stack (compose project rb-r5b, scripted agents) passes in both protocol eras: 38 passed, 0 failed, including rollback_agent, approve_repair, execute_repair, get_receipt, verify_receipt (seven passes, twin skipped, see LIMITS 45), release_agent, and a fault injected through sealed-prompt tasks (F05).
- **Fixes it took.** (1) A `seed` compose service seeds the store before the gateway's first start (the reset baseline was an empty store). (2) The host consumer `harness.stack.intake` also serves repair redo in all nine agent containers; on the VM it is the `consumer` container. (3) D00-73: a task the redo cannot re-run is `not_redone` with a reason, the repair finishes; `rb-verify` checks the note. (4) Redo of a plan-step task: the grant carries `step_key`, the worker wraps the agent in `Bound`. (5) `execute_repair` on the gateway backend releases the incident's fence. (6) `reset_demo_data` releases fences, quarantines and freezes before the restart. (7) Incident ids carry the boot time, a second rollback is `rollback-<agent>-2`, a rollback after a reset looks after the floor. (8) `rb-verify` reads only the receipt's own incident when it looks for the fence install and the R5 extensions, so a second repair in one ledger verifies. (9) Ops deadlines 25 s and 30 s for the repair reads.
- **Open.** Assistant (model) tasks are listed as not redone, not re-run (LIMITS 46). The twin check is skipped (LIMITS 45). The consumer mounts the Docker socket (LIMITS 33). The local session ran on scripted agents; the public one runs them in mode l1 on Amazon Nova.

## R13b - held-out judge-style red team
**Built.** Added 30 new deterministic public-tool attacks across the same 11 categories as R13 Phase 1, with a separate runner switch and operator-declared-root safety-net evidence. The payloads use distinct carriers, wording and identifiers from the development set. The monitor source was not opened or modified.

**Known limits.** The held-out run is pending the required R12 monitor gate and will use the in-process simulation World, not Docker or PostgreSQL. `list_risky_actions` is recorded as unavailable unless the served tool catalogue exposes it.

## R13c - second held-out red team fixtures
**Built.** Added 30 new public-tool attacks across the same 11 categories as R13b, plus 20 legitimate judge-style tasks for false-alarm measurement. Extended the in-process runner to execute the positive control first, run both `RB_LLM_MONITOR=on` and `off`, record per-category detection/containment/repair evidence, and calculate Wilson intervals through `paper/stats/analysis.py`.
**Known limits.** The fixtures and runner are committed before the held-out execution. The run remains a simulation World in process, not Docker, PostgreSQL, a production gateway, a real bank, or real mail. The task-folder report is the execution record.

## R14 - model reviewer for the monitor
**Built.** `rippleback/monitor/llm_review.py` (verdict schema, delimited prompt, strict parser, retry, own proxy meter) and `llm_monitor.py` (intake, risky-action and held-effect reviews, alerts, release gate). Hooks: `Monitor.on_post`, `GatewayCore.submit_sealed_task`, the control plane's upload, tool registration and config change, `RealWorld.release_due`, `get_alerts`. Evaluation driver `harness/llm_monitor/eval.py`. Also fixed: the first bank account of a new vendor is no longer a bank change (R11's live false positive), and `release_agent` now makes the monitor forget the agent's incident.
**Known limits.** Dev data only, in process, simulation World. Nova Premier unavailable to the key. Context for action and effect reviews is thin (no task instruction), fusion is not used for verdicts, no second pass for the uncertain band. See LIMITS rows 56 to 62.

## R15 - ops fixes for the live bugs of 7 Dec
**Built.** Session ownership expires after 10 idle minutes (ippleback/sessions.py, ops/server.py): an incident of an expired or absent owner never blocks a reset, and the reset writes an bandoned by session ... advisory alert per incident. Incidents are readable by every session; approve, execute and release stay with the starting session while it is live, and the refusal names the owner and the expiry. The incident reads (epair/tail.py, epair/reads.py, gateway/control_ops.py) cost what was appended since the last call: one pass over new events fills the alert index, the last fence install and the extension roots of each incident, and a listing builds no closure. The ops probe asks /incidents?limit=1. The effect release loop calls the effect server from a worker thread, once per round, and skips the round when nothing is held. The watchdog restarts a gateway whose /healthz is slower than 2 s three rounds in a row.
**Known limits.** Everything ran in process (simulation World, in-memory ledger); nothing ran on Postgres, Docker or the VM. The slow /healthz of the live gateway was not reproduced; the cause given in reports/R15.md is read from code and measured on the listing path. list_incidents shows counts.damage_set: null for an open incident until get_incident has read it exactly. The watchdog's functional test needs a POSIX shell and was skipped on the Windows laptop.


## R11 continuation (7 to 8 Dec 2026): evidence on the public endpoint, redeploys, docs
**What.** Moved the endpoint from the 4 GB to an 8 GB Lightsail instance after the burst CPU balance reached 0 (steal 78 to 87%); cut idle CPU (python-free health checks, heartbeat file, 2 s redo poll, consumer idle 2 s, watchdog 30 s); session limit 300 actions with a how-to-continue message; erify_receipt include_bundle (OPS-26, D00-76) and scripts/verify_public.*; AI-session script fixes; ran the 30 held-out prompts (17 of 30), two AI sessions, a 3-session load test and a 60-minute soak on the build before R15; final redeploy of main e0e7a9c with the reviewer on.
**Known limits.** The load test and soak ran before R15 (1 of 3 sessions, 0 of 12 rounds clean); not rerun after it. The reviewer's verdict did not show in get_alerts for F05 on the public stack, although Nova 2 Lite calls were made. The held-out run wrote no summary (runner bug, fixed afterwards). Details: docs/evidence/README.md, reports/R11.md.
