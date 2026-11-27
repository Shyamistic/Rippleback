# RULES.md — rules for every coding agent and human working on Rippleback

Read this file, the files in `contracts/` that your work item names, and your work item in
`Rippleback_design_and_plan.md` section 4.3. Nothing else is required reading, and nothing else is
authoritative. If this file and the plan disagree, the plan wins and you open an issue saying so.

Rippleback is an MCP gateway that records what every agent read and wrote, computes the damage set
of a root, contains it, repairs it, and issues a receipt anyone can recompute. Detection is
heuristic. Repair, given a root, is a theorem. Keep that split visible in the code.

---

## 1. Layout

```
rippleback/        core packages, mypy --strict clean
  ledger/          append-only hash-chained event log, bundle export
  store/           versioned record store, MCP tool server, read/write/predicate capture
  gateway/         MCP server for agents, token check, policy hook, upstream MCP client
  effects/         bank client, outbox, mail sink client, effect registry
  monitor/         detectors, signal fusion, root ranking
  contain/         containment ladder and fence
  closure/         pure closure() over a ledger view
  repair/          plan, preview, execute, verify, RepairStrategy base
  receipt/         receipt builder, Merkle roots, Ed25519 signing
  llmproxy/        OpenAI-compatible proxy, spend caps, context-hygiene check
  a2a/             A2A proxy (Tier 3)
  ops/             public ops MCP endpoint SEED's assistant connects to (contracts/ops_mcp.md)
agents/            agent runtime and the eight finance agents
harness/           workload generators, fault injection, twins, scorer, campaigns
baselines/         B1..B7 repair strategies
console/           Vite + TypeScript operator console
verify/            rb-verify. SEPARATE package. Must not import rippleback.
deploy/            compose files, container stubs, runbooks
contracts/         frozen interface contracts. Read-only unless you own the file.
paper/             paper sources, figures, tables
tests/             repository-level contract and boundary tests
docs/              NOTES.md index, AI_USE_LOG.md
```

Held-out fault families live in a separate private repository that only Agnibha can read. They are
never committed here and never mounted into the system under test.

## 2. Tooling

- **Python 3.13** in a project virtual environment at `.venv`. `requires-python` is `>=3.12` so the
  code must not use 3.13-only syntax; CI runs 3.13.
- `ruff` for lint and formatting, `mypy --strict` on `rippleback/`, `pytest` with `hypothesis` for
  property tests.
- `console/` is TypeScript with Vite.
- `make check` runs lint, types and tests and must pass before a pull request. On Windows there is
  no GNU make: run `.\make.ps1 check`, which runs the same commands.
- Dependencies are declared in `pyproject.toml`. `uv.lock` is the pinned resolution; regenerate it
  with `uv lock` when you add a dependency, and say so in your pull request.

### Setup

Linux, macOS, CI:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[dev]"
make check
```

Windows PowerShell:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\make.ps1 check
```

`rb-verify` has its own project and its own environment, because it must not see Rippleback's
dependencies either:

```bash
cd verify
python3.13 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

## 3. Contracts are frozen

`contracts/` defines every interface that crosses an owner boundary:

| File | Defines | Owner |
|---|---|---|
| `events.schema.json` | the event record, the hash chain rule, object reference grammar | Shyam |
| `tools.md` | the MCP tool surface, `_meta.rippleback`, error codes, event emission per tool | Shyam |
| `closure_spec.md` | rules R1–R5, the `queue.claim` refinement, worked examples | Shyam |
| `receipt.schema.json` | the receipt | Shyam |
| `bundle.md` | the export bundle and the `rb-verify` CLI and report | Agnibha |
| `console_api.md` | the operator console WebSocket stream and REST API | Agnibha |
| `manifest.schema.json` | the fault manifest and ground-truth labels | Agnibha |
| `invariants.schema.json` | the declarative business invariants of the bundle (`state/invariants.json`) | Agnibha |
| `strategy.md` | `RepairStrategy`, shared by repair and every baseline | Shyam |
| `ops_mcp.md` | the public ops MCP endpoint: its tools, result and error envelope, pagination and limits | Shyam |
| `DECISIONS.md` | every place the plan was ambiguous and what we chose | both |
| `CHANGELOG.md` | each contract revision and the work items that must act on it | both |

Do not change a contract file without its owner's approval. Code against the contract and use a
fake when your dependency has not landed; `contracts/fixtures/` holds valid examples you can load
directly in tests. If a contract is wrong, say so in your `NOTES.md` entry and raise it with the
owner; do not work around it silently.

## 4. Safety rules

- No credentials in this repository and none in any agent container. The gateway container holds
  provider, bank and mail credentials in its own environment. Compose reads them from the
  environment or an untracked `deploy/.env`; `deploy/.env.example` shows the names only.
- Every state change goes through the gateway. No component writes business state directly.
- The `events` table is append-only: INSERT only for the gateway role, with a trigger that rejects
  UPDATE and DELETE.
- No network calls in unit tests. No clock reads without an injectable clock. No sleeps longer
  than 50 ms in unit tests.
- Seeds are explicit and logged. A run that cannot be reproduced from its seed is a bug.
- Nothing writes to `contracts/fixtures/` at test time.

## 5. Independence rules

These exist so that the finale and the paper are not graded by their own author:

- `verify/` must not import `rippleback`, must not read Rippleback source, and must be implemented
  from `contracts/` alone.
- Code under `rippleback/monitor/` must not import `harness.faults*` and must not read any path
  under `harness/faults`. The monitor author sees fault **categories**, never sealed instances.
- The held-out fault repository is never mounted into the system under test.
- `tests/test_import_boundary.py` enforces the first two rules. If it fails, the design is wrong,
  not the test.

## 6. Output of every work item

1. Code and the tests listed in the item's acceptance section. Acceptance tests are not optional
   and are not allowed to be weakened; if one cannot pass, stop and report.
2. A short entry appended to `NOTES.md`: item id, what was built, known limits, anything the next
   item must know.
3. One line appended to `docs/AI_USE_LOG.md`: date, work item, agent, model, what it produced and
   who reviewed it. This feeds the AI-use disclosure that ICML 2027 and IEEE S&P require, so an
   unlogged session is a compliance problem, not a style problem.
4. Small, atomic commits with conventional messages (`feat:`, `fix:`, `docs:`, `chore:`,
   `refactor:`, `test:`, `perf:`, `ci:`) that name the work item, for example
   `feat(W01): hash-chained append with group commit`. One logical change per commit: a module, a
   group of tests, a fix, a document section. Every commit must pass `make check` on its own. A
   typical work item lands in 8 to 15 commits. No empty, filler or whitespace-only commits, and
   never squash: the jury and the paper's reviewers may read this history, so each commit should
   show a real step.

## 7. Style

- Small modules. One responsibility per module. No module over roughly 400 lines.
- Typed dataclasses or pydantic models at every boundary; plain dicts only inside a function.
- Structured JSON logging with `incident_id`, `task_id` and `seq` where they exist.
- Errors are explicit types, never bare `Exception`. Tool errors use the codes in `tools.md`.
- Plain direct language in comments, docstrings and documents. No marketing.
- Do not refactor another owner's package to suit yours. Ask for the change.

## 8. How to start a work item

1. Read your item in section 4.3 of the plan: owner, dependencies, what it produces, acceptance.
2. Read this file and only the contract files your item names. Do not read another member's
   implementation if an independence rule in section 5 covers your item (W10 `rb-verify` in
   particular: `contracts/` only).
3. Check your dependencies. If one has not landed, write a fake behind the contract's interface in
   your own package under `_fakes.py` and keep going. Never block.
4. Create a branch `w<NN>-<slug>`, for example `w06-closure-engine`.
5. Write the acceptance tests first where it is cheap. They are already specified; copy them from
   the plan into test names so a reviewer can map them one to one.
6. Run `make check` (or `.\make.ps1 check`) before every commit.
7. Finish the item: code, tests, `NOTES.md` entry, AI-use log line, commits. Then stop. Do not
   start the next work item, and do not add capability the item did not ask for — scope creep
   before 2 Dec is the main risk to the core proof.
8. If you need a contract change, a decision, or a dependency that does not exist, write it in
   `NOTES.md` and tell the owner. Do not guess at a product decision.

## 9. What "done" means for the project

A work item is done when `make check` passes, its acceptance tests pass with evidence pasted in the
pull request, and the two output files (`NOTES.md`, `docs/AI_USE_LOG.md`) are updated. A tier is
done when its checkpoint in section 4.5 of the plan is green.
