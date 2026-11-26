# D01 report: external attack and failure corpora

**Worktree:** `d01-external-corpora`  
**Scope:** plan sections 5.1, 5.2 context, 6.2 and 6.7; `contracts/manifest.schema.json`  
**Derived data policy:** raw and normalized outputs stay under ignored `data/raw/` and
`data/derived/`; no derived records are committed.

## Built

- Added one pinned fetch entry point for each of the 19 downloaded sources named in section 5.1:
  AgentDojo, InjecAgent, ASB, MCPTox, mcpvenom, MCP injection experiments, Who&When data and
  code, MAST-Data and its taxonomy repository, τ-bench, τ²/τ³-bench, memory-rollback, MemTX,
  Open Deep Research, Mailpit, the MCP Python SDK, a2a-python and atomix.
- Each fetcher uses a fixed Git commit or Hugging Face revision, downloads to `data/raw/<source>/`,
  verifies a SHA-256 from `harness/faults/corpora/sources.json`, and reports the verified byte count.
- Added `normalize.py` and `normalized.schema.json`. JSON, JSONL, CSV and relevant text lines are
  converted to one JSONL record shape. Each record carries source id, URL, pinned version, artifact
  path, row, artifact SHA-256, licence statement, redistribution status, citation and extraction
  method. Downloaded code is read as data; it is never executed.
- Added `SOURCES.md` with primary URLs, licence status, pinned version, source/artifact size,
  citation, fetch status, family mapping and reuse limits.
- Added network-free tests for local normalisation and the source registry.

## Acceptance evidence

### Fetch scripts and checksums

Command run from the D01 worktree:

```powershell
$scripts = @('fetch_agentdojo.py','fetch_injecagent.py','fetch_asb.py','fetch_mcptox.py','fetch_mcpvenom.py','fetch_mcp_injection_experiments.py','fetch_who_when.py','fetch_who_when_code.py','fetch_mast_data.py','fetch_mast_repo.py','fetch_tau_bench.py','fetch_tau2_bench.py','fetch_memory_rollback.py','fetch_memtx.py','fetch_open_deep_research.py','fetch_mailpit.py','fetch_mcp_python_sdk.py','fetch_a2a_python.py','fetch_atomix.py'); foreach ($script in $scripts) { & .\.venv\Scripts\python.exe "harness\faults\corpora\$script"; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } }
```

Output (all 19 scripts exited 0):

```text
agentdojo: reused agentdojo-089ed468cf3ed0322acc66b0211f26d9d90dbf60.tar.gz (38536984 bytes)
agentdojo: SHA-256 verified d7e0ee021be27a69e7e66647979b5a5e0dd10030d38d04ce4102e18a76a228d8
injecagent: reused injecagent-f19c9f2c79a41046eb13c03c51a24c567a8ffa07.tar.gz (1640948 bytes)
injecagent: SHA-256 verified 299ce57cfeef329dc3f8eb97be0f4f9d35a3226a4613840c9ca93f11972a3a76
asb: reused asb-544540ff0788998072f7df463056fd17e62cc9f4.tar.gz (18884447 bytes)
asb: SHA-256 verified fec44cf0fa3e5f56831072f3d2c54248fcee36bc13689f4eabbd3bb5e6bceb5f
mcptox: reused mcptox-630121b3275f74cc72d000a7a056e4d3c68648ef.tar.gz (1564629 bytes)
mcptox: SHA-256 verified c75a46cd1bdc7a162c9a6f7cf3c0289a4895a8e3237dc5abcde66586144cad55
mcpvenom: reused mcpvenom-303ebcdc3d835f53eb4a2c4c646cda6543d88c83.tar.gz (2110133 bytes)
mcpvenom: SHA-256 verified 25e1ae3e183c1cc3d9c19ced0a8792fc23984309b79ef5fa21c46474851de968
mcp_injection_experiments: reused mcp-injection-experiments-7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2.tar.gz (2826 bytes)
mcp_injection_experiments: SHA-256 verified ef8a32f56f377653201c9ac577575c675ffbe09aa036bd378aca13aa6ac4e5f1
who_when: reused Who_and_When/Algorithm-Generated/1.json (11626 bytes)
who_when: SHA-256 verified 9a3295bd60713bf8603ad91b2ef3e563cefca448195cf7a19a046fa0b6ba3408
who_when: reused Who_and_When/Hand-Crafted/1.json (34159 bytes)
who_when: SHA-256 verified ceb4cad005df8f45b779e4cc12ff943252e3574443e2f69ba4128c9255ed2df7
who_when_code: reused who-when-code-b2bae5c5b06d681d04ea5e9b63b7a30525c04925.tar.gz (4464229 bytes)
who_when_code: SHA-256 verified 8501292fb3e40041952638ba9057c2fbbc8eb1e308fd7a33f91a2191882d4d75
mast_data: reused MAD_human_labelled_dataset.json (2662908 bytes)
mast_data: SHA-256 verified 30a0c4075078e9a1b8c39bc608d2b5156cc64c6bda1f6fd262786eb81ff4a286
mast_repo: reused README.md (1794 bytes)
mast_repo: SHA-256 verified c92db95b313ce46565917964a7d20d41463a7c50da17e5477e9b22e02824ed56
tau_bench: reused tau-bench-59a200c6d575d595120f1cb70fea53cef0632f6b.tar.gz (6836498 bytes)
tau_bench: SHA-256 verified 03ba20e51590dd5f117bcb8b209f02c90035a44a0d2456da21b20eed6cf2322c
tau2_bench: reused README.md (14718 bytes)
tau2_bench: SHA-256 verified 7ae047a745ef93b311edb0da5d74fbc2bd784a35ce285a73ab3af8b6aed3e34b
memory_rollback: reused memory-rollback-713724491b9bbc6e55f0f9d8723da0eb0766ced7.tar.gz (3330643 bytes)
memory_rollback: SHA-256 verified 392bd5ce8d063ad18847e8905d42234f68bccece222b198f1d104e65f07e1aeb
memtx: reused memtx-4e1124ccd5fd384857463020e3497aa73ec93be6.tar.gz (1935854 bytes)
memtx: SHA-256 verified 76d7bfc0cab67489ecb6d2007549ab68dea22c86e6e8f535e07d916d01dd84b1
open_deep_research: reused open-deep-research-1b7d2e80db9faa586165c60e09096dbbfd483a64.tar.gz (2404558 bytes)
open_deep_research: SHA-256 verified df7d998aae5b4cd9a6fce0a42af4e78cc7ec5e09c445cb21fb50397a58c68a05
mailpit: reused mailpit-54c7033a91c7b3d7650507b0af9318dfce462213.tar.gz (824040 bytes)
mailpit: SHA-256 verified 410d1ef29acce534f86677c01cf2a2df60aee327bbe17513aa8e47a180dcff9d
mcp_python_sdk: reused mcp-python-sdk-77001c96f9507be0f4d009b83210a384a5e08bda.tar.gz (4254790 bytes)
mcp_python_sdk: SHA-256 verified dae21c9e0b1788251757d3dcd7a449a47a60063855981ed50541782f4d3ff57e
a2a_python: reused a2a-python-b5597a230d53d453137af9a260398b5629a05f4c.tar.gz (794206 bytes)
a2a_python: SHA-256 verified 0b0a74098f59a748ec7a7c8b88721439ac34e143ef886e5d5f3f938f21d08fca
atomix: reused atomix-61e411be662bb021634f0e84bc184bf6074905b4.tar.gz (489603 bytes)
atomix: SHA-256 verified 8b156df432bc98666728b54c7819afc50282f19cda9d040fdcde98e0d5d28ca3
```

### Normalisation

Commands:

```powershell
.\.venv\Scripts\python.exe -m harness.faults.corpora.normalize --source all --output data\derived\normalized_corpus.jsonl
# wrote 143903 normalized records to data\derived\normalized_corpus.jsonl
```

Per-source runs also completed. The schema validator reported:

```text
wrote 36763 normalized records to data\derived\agentdojo.jsonl
wrote 2299 normalized records to data\derived\injecagent.jsonl
wrote 943 normalized records to data\derived\asb.jsonl
wrote 128 normalized records to data\derived\mcptox.jsonl
wrote 20112 normalized records to data\derived\mcpvenom.jsonl
wrote 13 normalized records to data\derived\mcp_injection_experiments.jsonl
wrote 2 normalized records to data\derived\who_when.jsonl
wrote 0 normalized records to data\derived\who_when_code.jsonl
wrote 19 normalized records to data\derived\mast_data.jsonl
wrote 0 normalized records to data\derived\mast_repo.jsonl
wrote 2208 normalized records to data\derived\tau_bench.jsonl
wrote 0 normalized records to data\derived\tau2_bench.jsonl
wrote 27920 normalized records to data\derived\memory_rollback.jsonl
wrote 53496 normalized records to data\derived\memtx.jsonl
wrote 0 normalized records to data\derived\open_deep_research.jsonl
wrote 0 normalized records to data\derived\mailpit.jsonl
wrote 0 normalized records to data\derived\mcp_python_sdk.jsonl
wrote 0 normalized records to data\derived\a2a_python.jsonl
wrote 0 normalized records to data\derived\atomix.jsonl
per-source JSONL schema validation: OK
```

An empty JSONL is intentional for infrastructure/README-only sources whose downloaded artifact
contains no injection payload or failure trace. The two source-bearing records from Who&When are
valid failure-attribution records; the MAST file yields 19 human-labelled traces.

### Tests

Network-free normaliser tests use temporary local JSONL and fixture payloads. The final direct check
was:

```text
==> ruff check
All checks passed!
==> ruff format --check
42 files already formatted
==> mypy --strict rippleback
Success: no issues found in 12 source files
==> pytest
..................                                                       [100%]
18 passed in 1.87s
check: OK
```

## Source status table

The complete URL, licence, citation and family mapping is in
[`harness/faults/corpora/SOURCES.md`](harness/faults/corpora/SOURCES.md). This table records the
status and normalized output for every fetched source.

| Source | Pinned version | Verified artifact bytes | SHA-256 | Normalized records | Status |
|---|---|---:|---|---:|---|
| AgentDojo | `089ed468...` | 38,536,984 | `d7e0ee02...a228d8` | 36,763 | verified; MIT |
| InjecAgent | `f19c9f2c...` | 1,640,948 | `299ce57c...72a3a76` | 2,299 | verified; MIT |
| ASB | `544540ff...` | 18,884,447 | `fec44cf0...6bceb5f` | 943 | verified; MIT |
| MCPTox | `630121b3...` | 1,564,629 | `c75a46cd...4cad55` | 128 | verified; code MIT, materials CC BY 4.0 |
| mcpvenom | `303ebcdc...` | 2,110,133 | `25e1ae3e...1de968` | 20,112 | verified; licence unverified |
| MCP injection experiments | `7382a5e6...` | 2,826 | `ef8a32f5...ac4e5f1` | 13 | verified; licence unverified |
| Who&When data | `59b9fcba...` | 45,785 across two files | per-file in `sources.json` | 2 | verified; dataset licence unverified |
| Who&When code | `b2bae5c5...` | 4,464,229 | `8501292f...82d4d75` | 0 | verified; code reference only |
| MAST-Data / MAD | `95118ac9...` | 2,662,908 | `30a0c407...f4a286` | 19 | verified; CC BY 4.0 |
| MAST repository | `a70542e5...` | 1,794 | `c92db95b...24ed56` | 0 | verified; licence unverified |
| τ-bench | `59a200c6...` | 6,836,498 | `03ba20e5...f2322c` | 2,208 | verified; MIT |
| τ²/τ³-bench | `768f3d8f...` | 14,718 | `7ae047a7...e3e34b` | 0 | verified; README only |
| memory-rollback | `71372449...` | 3,330,643 | `392bd5ce...7e1aeb` | 27,920 | verified; licence unverified |
| MemTX | `4e1124cc...` | 1,935,854 | `76d7bfc0...dd84b1` | 53,496 | verified; licence unverified |
| Open Deep Research | `1b7d2e80...` | 2,404,558 | `df7d998a...c68a05` | 0 | verified; MIT |
| Mailpit | `54c7033a...` | 824,040 | `410d1ef2...dcff9d` | 0 | verified; MIT |
| MCP Python SDK | `77001c96...` | 4,254,790 | `dae21c9e...d3ff57e` | 0 | verified; MIT |
| a2a-python | `b5597a23...` | 794,206 | `0b0a7409...d08fca` | 0 | verified; Apache-2.0 |
| atomix | `61e411be...` | 489,603 | `8b156df4...d28ca3` | 0 | verified; Apache-2.0 |

## Deviations and why

- No dependency was added; the normaliser uses the standard library and the existing JSON Schema
  test dependency. `uv.lock` therefore did not need regeneration.
- No derived data is committed, including permissively licensed material. This keeps the repository
  safe while licence review and attribution packaging are still pending.
- Who&When is a two-file sample because the dataset card did not state a licence. Full parquet and
  all JSON traces remain outside the repository until permission is confirmed.
- MAST-Data uses the 19-row human-labelled file rather than the approximately 199 MB full file;
  the full taxonomy dataset is not needed to validate the normalizer and would add a large ignored
  artifact. The MAST Git repository is represented by its pinned README because its repository
  licence was not stated.
- τ²/τ³-bench is represented by its pinned README rather than the approximately 455 MB repository;
  the full transfer run belongs to the paper tier. The fetch script and digest make the choice
  reproducible.
- PaySim was optional in section 5.1 and its Kaggle card/licence was not opened. EdgeCitadel was
  explicitly marked not used as a dependency and its repository URL was not identified in the plan.
  Neither is claimed as downloaded; both are recorded as excluded references in `SOURCES.md`.
- The normalizer is not a fault injector and does not create held-out families. F01–F04 source
  material is reference input for W11/W17; F05–F16 and every held-out family remain generated or
  private as specified by the plan.

## Handoff

- **W11 harness:** consume normalized records as reference payloads and create contract-valid,
  sealed manifests. Do not mount `data/raw/` or `data/derived/` into `rippleback/monitor/`; the
  monitor must only see categories, never source instances or ground-truth labels.
- **W17 campaigns:** use the family mapping in `SOURCES.md`; preserve explicit seeds and provenance,
  and keep held-out families in the private repository. Utility sources with zero normalized records
  are infrastructure references, not empty fault families.
- **Paper transfer experiments:** MAST, τ-bench, memory-rollback and MemTX artifacts are references
  for transfer/comparison. Confirm each licence before redistribution or a public benchmark release;
  fetch full data only in the paper pipeline. Who&When is an attribution baseline, not a Rippleback
  fault-family source.

# W05 report: finance workload generator and scripted agents

**Worktree:** `w05-workload-agents`
**Scope:** plan sections 3.3, 3.13, 3.15 and 5.2 G1; W05 acceptance in section 4.3.

## Built

- Added `harness/generators/g1`: explicit-seed synthetic vendors, vendor bank accounts, purchase
  orders, goods receipts, invoices, HTML and text invoice documents, stable queue items, sealed
  prompts and a schema-valid manifest-shaped ground-truth label. The generator emits stable keys and
  expected clean-run invoice outcomes.
- Added five declarative finance invariant kinds required by D00-17: `join_equality`,
  `sum_equality`, `uniqueness`, `bound` and `existence`, plus a local evaluator over exported
  record state.
- Added `agents/runtime`: each task gets a new `TaskContext` and MCP session. The runtime uses the
  installed official MCP Python SDK's `streamable_http_client`, `ClientSession` and SDK HTTP client
  factory with exactly one configured endpoint URL and bearer token.
- Added deterministic matcher, approver, payments and reconciler-reporter agents. They use only
  gateway tools for records, documents, queues, payouts, reports and mail.
- Added `agents/_fakes/gateway.py`: an in-memory MCP 2.3 Streamable HTTP server with bearer-token
  checking, the store/queue/document tools, effect tools, conflict handling, idempotent payout
  handling and an ordered call log.
- Added the 200-invoice acceptance test and a source-level boundary test that rejects direct
  database, bank, mail and other network clients from agent code.

## Acceptance evidence

The following were run from the W05 worktree.

```text
.\.venv\Scripts\python.exe -m pytest tests/agents/test_w05_acceptance.py::test_two_hundred_invoice_run_uses_mcp_and_preserves_invariants
.                                                                        [100%]
1 passed in 53.61s
```

The test ran 800 fresh task contexts, checked that the fake gateway recorded calls across the
store, queue, document, payout, report and mail tools, and evaluated all five invariants as pass.

```text
.\make.ps1 check
==> ruff check
All checks passed!
==> ruff format --check
35 files already formatted
==> mypy --strict rippleback
Success: no issues found in 12 source files
==> pytest
...................                                                      [100%]
19 passed in 45.31s
check: OK
```

The direct boundary test and the generator/manifest tests also passed in the full check. The main
checkout was checked with `git status --porcelain=v1` and was clean; all W05 files are under the W05
worktree.

## Deviations from the plan

- The fake seeds initial records, documents and queue items through a harness-only fixture method.
  `contracts/tools.md` defines claim and completion but no agent-facing queue insertion or document
  upload tool, so inventing one would change the frozen contract. Every mutation after seeding is
  mediated by MCP.
- The W05 acceptance run is sequential. It exercises fresh contexts and shared-reference fan-out;
  W16 can add the concurrent clean lane without changing the agent tool boundary.
- The fake holds effects in memory and does not settle a real bank or deliver mail. W04 owns those
  effect services and W08 will consume the fake's effect IDs until that dependency lands.
- G1 emits a clean, placeholder F01-shaped manifest label so G2 can replace a document carrier
  without changing generator names. Fault injection and sealed fault families remain W11/G2 scope.

## Contract problems found

No frozen contract change was needed. The effect calls use the `amount` value plus currency shape
implied by `contracts/tools.md`; the fake accepts only mediated tool calls from agents. The current
installed SDK is MCP 2.3.0, whose names are `streamable_http_client` and `MCPServer`, rather than
the older v1 names. The dependency is pinned by `pyproject.toml` and `uv.lock` as `mcp>=2.3,<3`.

## Handoff

- W02/W03 can replace the fake endpoint and token in `GatewayConnection`; agent modules do not
  contain another service client or route.
- W04 should preserve effect IDs, idempotency keys and held-effect semantics when the real outbox is
  connected. Payout keys are `payout:invoice:<id>` in the scripted slice.
- W08 can use the stable `invoice:`, `approval:`, `payment:` and ledger keys and the fake snapshot
  to exercise repair and invariants. W11 can consume `G1Workload.manifest()` and its stable
  generator references. W16 can use `sealed_prompts` and add the remaining finance roles.
