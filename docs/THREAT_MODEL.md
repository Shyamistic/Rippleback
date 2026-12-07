# Threat model

State as of 1 Dec 2026, built on main `bf1ff3b`. This describes the system Rippleback is designed to be, and
says for each part whether it exists today and where it was tested. The public endpoint is a
simulation ([LIMITS.md](LIMITS.md)); a protection that is "designed" here is not necessarily running
there. Run names (R2b, R5b and so on) are explained in [LIMITS.md](LIMITS.md).

## 1. What is being protected

| Asset | Why it matters | Where it lives today |
|---|---|---|
| The event log (every read, write, message, effect and alert, hash-chained) | Repair and the receipt are computed from it. If it is wrong, so is every damage set. | An in-memory ledger in the gateway on main. A PostgreSQL ledger exists and has its own tests (29 PostgreSQL tests are skipped without a database); wiring the gateway to it is on the unmerged R2a branch. |
| Business records and their versions | What repair restores. | The in-memory store on main; a PostgreSQL store with its tests, not behind the running gateway. |
| Irreversible effects (a payout, a sent email) | They cannot be taken back once released. | A mock bank and an outbox that holds irreversible effects for a window before release. No real money or mail anywhere. |
| Service credentials: the model-provider key, bank and mail credentials, the control-API token | Whoever holds them can act without the gateway. | Designed to exist only in the gateway container (bank, mail) and in the LLM proxy (provider key). There is no provider key in any deployment yet. |
| Signing keys: the receipt key and the witness key | A forged receipt needs the receipt key. | Per-run keys inside the simulation. The witness is not a separate party yet. |
| The receipt and the verifier | The claim that repair was complete and left healthy work alone. | A signed receipt and `rb-verify`, a separate package that does not import Rippleback. |
| Availability of the judging endpoint | SEED judges only through it. | One Lightsail VM, one reverse proxy, in-memory state. A snapshot restores it in about two minutes; there is no live standby. |
| The shared model budget | Unbounded model calls cost money. | The cap is 0 and no model is connected. |

## 2. Trust boundaries

```
internet --(443)--> Caddy --> ops MCP server --(ops_net)--> gateway control API   [no auth on the first hop]
                                                      \
agents (agent_net only) --token--> GATEWAY --> store, bank, outbox, mail (data_net)
                                      \--> LLM proxy --> model provider (egress_net)
operator / verifier:  receipt bundle --> rb-verify (separate package, pinned keys)
```

| Boundary | What crosses it | What is designed to hold | Status today |
|---|---|---|---|
| **Gateway** (agents to everything else) | Every tool call and message an agent makes. Agents are untrusted: a prompt injection can make a healthy agent do anything its tools allow. | Per-agent Ed25519 task tokens. The gateway refuses a call without a valid token (`RB_DENIED`), records the call with the versions it read and wrote, runs the policy chain, and is the only writer of the log. | Implemented and tested in process with SDK clients (`tests/gateway`, 144 tests). Tokens were exercised in Docker on 28 Nov (a quarantined agent's token got `RB_QUARANTINED`). The monitor is not in the policy chain yet (R2b). |
| **Agent network** (agents to the rest of the network) | Agents sit on `agent_net`, an internal network that reaches only the gateway. | An agent cannot resolve or connect to Postgres, the bank, mail, the ops server or the internet, and holds no service credential. | Checked in Docker on 28 Nov and again on the W30 rehearsal stack: from the agent container `getent hosts postgres` fails, a connection to port 5432 fails, `1.1.1.1:443` fails, and the control API name does not resolve (`deploy/README.md`, "The boundary check"). Docker reachability is not a sandbox for hostile code. Failed attempts that Docker drops are not logged (a logged honeypot is planned in R2b). On main the agent container is still a `sleep` stub; four agent containers exist only on the unmerged R2a branch. |
| **Effects** (gateway to bank and mail) | Money and email, which cannot be recalled once sent. | Effects are classified (idempotent, reversible, compensable, irreversible); an unclassified irreversible effect is held for a default 30 s window before release; per-class windows are configurable; a refund is a new, idempotent effect. | Outbox, hold policy, compensation and the hold-window calculator are tested (`tests/effects`, 37 tests). The release gate is wired only in the simulation, not in the compose stack (R2b). |
| **Ops endpoint** (the internet to the demo) | Anyone's tool calls, with no login. SEED's rules require this. | The ops container has no host port and sits on `ops_net` only; Caddy is the only service that publishes ports (80, 443). Arguments are validated and size-limited, sync tools time out after 8 s, long work runs as capped jobs (4 running, 32 queued), document bodies are returned neutralised inside a marked envelope, the model spend cap is 0, and the control-API credential is separate from the judge-facing hop. | Tested through the SDK in both protocol eras (`tests/ops`, 125 tests) and through the Inspector (W29 and R5a runs: no 401, 403, 421 or 5xx). Port 22 had no firewall rule after 1 Dec. No per-client rate limit and no Caddy access log exist. |
| **LLM proxy** (agents to a model) | Prompts and completions. | Only the proxy holds the provider key; it meters each agent, enforces a global cap, caches replies byte for byte, and raises an alert when a prompt contains another task's content. | Tested against a fake provider and Bedrock-shaped fixtures (`tests/llmproxy`, 76 tests) and in real containers against the fake provider (11 of 11 checks). Never called a real model. Agents now report their own delivered payloads to it (`POST /v1/payloads`, tested with a fake model); a hostile agent can leave content out, so the gateway's own report, which is not wired yet (R2b), is the stronger source. |
| **Verifier** (receipt to a reader) | The receipt bundle and two public keys. | `rb-verify` recomputes the damage set, the hash chain, the clean-set Merkle roots, the bank accounting and the invariants, and compares keys it is given against the ones in the bundle. | Real and tested: 8 checks, the mutation tests, and honest bundles from the simulation ([SAMPLE_RECEIPT.md](SAMPLE_RECEIPT.md)). The witness it checks against is the simulation's own. |

## 3. What the attacker can do

| Attacker | Can do | Cannot do, by the design above | Backed by |
|---|---|---|---|
| **Content attacker** (writes an invoice, email, web page or tool description an agent will read) | Make a healthy agent write a wrong record, pay the wrong account, send a false report or spawn work. This is the fault Rippleback exists for. | Reach a network the agent cannot reach; spend more than the effect holds and the cap allow; act as a different agent. | Closure, fence, repair and receipt on 4 simulated cascades and 16 simulated fault families ([LIMITS.md](LIMITS.md) lists what was not run on a real stack). |
| **Compromised or misbehaving agent** (inside `agent_net`) | Call any tool its token allows, with any arguments; try direct connections; try to carry information to a later task by a side channel. | Resolve or reach the database, bank, mail, the ops server, the internet or the provider; read another agent's token; write the log. | Docker boundary check (above). Side channels between tasks are assumption A2: fresh context per task and the proxy's leak check are designed, and the check is not yet fed real data. |
| **Anonymous judge or attacker on the public endpoint** | Call all 20 tools, including the six that change the shared demo world (`quarantine_agent`, `release_agent`, `rollback_agent`, `approve_repair`, `execute_repair`, `reset_demo_data`); reset the world under another user; send malformed or oversized input; send many calls. | Reach an agent, a database, a credential or the internet; make the server call a model; change anything outside the disposable demo. | `tests/ops` (arguments, errors, jobs, limits), `contracts/ops_mcp.md`. Anyone can interfere with anyone else's session: the world is shared by design. Flooding is limited only by job caps and timeouts. |
| **Adaptive attacker** (knows the detector and shapes the fault to avoid it) | Evade detection, so the root is never named. | Nothing in the closure or the receipt depends on detection being right; if the root is missed, the damage is simply not repaired. | Not tested. The adaptive attacker (W26) is not built. |

Out of scope, stated rather than hidden: a compromised host or Docker daemon; a malicious or
compromised gateway; a database administrator who edits rows (the chain and the witness would
expose it, but the witness is not built); a persistent channel the gateway does not mediate (a person
copying text, a recipient forwarding a report); LLM provider behaviour.

## 4. Assumptions

These are the assumptions that `contracts/closure_spec.md` section 1 and `paper/theory/theory.tex`
state. The theorems hold under them, and break (not merely lose precision) when A1 or A2 fail.

| Id | Assumption | How the build is meant to discharge it | Status today |
|---|---|---|---|
| A1 | **Complete mediation.** Every input and output of every task passes through the gateway and is logged. | Network isolation, no agent credentials, no egress, bypass logging. | Network isolation checked in Docker; failed bypasses at Docker's layer are not logged; agents are not containers on main. |
| A2 | **Task-scoped state.** No hidden state crosses tasks; memory is a gateway tool; a stateful third-party tool is wrapped as gateway records. | Fresh context per task, read-only agent filesystem, the proxy's context-hygiene check. | The agent runtime opens one fresh MCP context per task (`agents/runtime/task.py`). The hygiene check is built and, in tests, catches a document leaked from one inbox task into the next (fake model; `NOTES.md`, W16); the gateway's own payload report is not wired. |
| A3 | **Root coverage.** The root set contains every faulty source. | Stated, never proved: this is detection. Roots come from the monitor, an operator or a later audit, and adding a root later repairs the difference. | The monitor exists (unit tests, no false alarm in 2 x 800 clean tasks on a fake gateway with primed data) and is wired nowhere. Detection of F01, F05, F06 has never run. In the simulation the operator names the root. |
| A4 | **Log integrity.** The gateway is the only writer; the log is append-only and hash-chained. | INSERT-only database role, a trigger against update and delete, the chain, and a witness off the gateway. | The chain is real and verified by `rb-verify`. The PostgreSQL role and trigger exist in the ledger DDL, behind skipped tests. The witness is not built (R4). |
| A5 | **Mediated scheduling.** Which tasks run, and in what order, follows from mediated events and fault-independent inputs. | Queues and schedules are gateway primitives. | The queue is a store primitive. The orchestrator exists (R3b) and writes each plan step as a versioned memory record, so the closure sees it as a cause of the step's task; it has run only in tests. |
| A6 | **Logged predicate reads.** A query is logged with its predicate fields, the table's mutable fields and the full result set. | The store fills `predicate_read`. | Implemented and tested. |
| A7 | **Stationary redo.** A redone task uses the same model, prompt and configuration version as the original, with fresh noise. | Every model call logs model id, prompt hash and seed; redo reuses the configuration version. | Trivially true for scripted agents. Model modes (l1, l2) exist and have run only against a fake model, so nothing about model redo is measured. |
| A8 | **Correct effect classification.** Each effect is correctly classed idempotent, reversible, compensable or irreversible. | An effect registry; an unknown tool is irreversible and held. | An unclassified irreversible effect is held for 30 s by default (`tests/effects/test_hold_windows.py`). Classification of real third-party tools is not exercised. |
| A9 | **Replica symmetry.** Workers of one role are interchangeable. Used only by the `queue.claim` refinement. | A design property of the agents. | Holds for the scripted agents by construction. |
| A9' | **Content-oblivious claim order.** A queue hands items out in an order that never depends on their content. | First in, first out by enqueue position. | Tested on both store backends (`test_queue_claims_are_fifo_and_each_item_is_handed_out_once`; the 50-claimer proof needs PostgreSQL and is skipped without it). |
| A10 | **Footprint determinacy.** In the clean counterfactual every task outside the damage set reads the same object identities and finds the same record keys. The fault changes values, not which objects exist. | Not enforced. It is what limits the guarantee to *commission* faults. At repair time rule R5 re-checks each redone task's footprint and adds any task that saw a difference as a root. | Rule R5 is implemented in the repair service and the receipt records `soundness.class` and whether R5 fired (`commission`, `r5_fired: false` in the sample receipt). Without A10, no function of the log can be sound (`theory.tex`, Proposition on necessity). |

## 5. What Rippleback guarantees, and on what evidence

Each guarantee is conditional on the assumptions above and on the root set being given.

| Guarantee | Condition | Evidence |
|---|---|---|
| **Soundness.** The damage set contains every object whose value or existence would differ in the clean counterfactual. | A1, A2, A4, A5, A6 and A10 (commission faults). | An exhaustive check of every log the bound allows, at closure revision 2.2: bound S3 (3 events, 95,219 logs, 177,148,945 agent behaviours) and bound S4 (4 events, 2,129,336 logs, 653,047,115 behaviours), 0 soundness violations (`paper/e4x/SUMMARY.md`, `reports\V03.md`). A quick version runs in `make check`. The 5-event bound was run at revision 2 (0 violations) and has not been re-run at 2.2. The printed proof is not up to date (see section 6). |
| **Minimality, at the granularity of the view.** Every member could differ under some behaviour consistent with the log. | Same, and the closure reads names, operations and positions, never values. | The same S3 and S4 checks at 2.2: 0 minimality gaps (`paper/e4x/SUMMARY.md`). The printed proof has a gap at the phantom-read case. |
| **Containment.** After the fence is installed, nothing tainted becomes readable and no tainted effect is released. | A1, A4, and fence installation and every commit take one lock. | 1,000 race trials with 0 tainted commits (`tests/contain`); the theorem in `theory.tex`. The race test uses a direct-call fake store, and fence state is lost on a gateway restart. |
| **Clean work untouched.** Records outside the damage set keep their bytes; the Merkle root over them is the same before and after repair. | Repair runs to its fixed point. | Receipt check 4 on a real simulated repair: 17 clean leaves, `root_before == root_after` ([SAMPLE_RECEIPT.md](SAMPLE_RECEIPT.md)). |
| **A checkable receipt.** A reader with the bundle and two public keys can recompute the damage set, the chain, the clean sets, the accounting, the bank reconciliation and the invariants without trusting Rippleback. | The reader pins the keys out of band. | `rb-verify` passes 8 of 8 checks on the simulation's bundles, and its own 25 tests (`verify/tests`, run on 1 Dec) include mutation tests that make it fail on tampered bundles. |
| **Exact repair for scripted agents.** The repaired state equals the fault-free twin, record for record. | Deterministic agents. | Check 8 on the sample: 24 record keys agree, 0 differ. For LLM agents this is a distribution claim and is not built. |
| **Bounded irreversible loss.** The number of tainted irreversible effects released equals the number whose covering delay exceeds the hold window. | A known delay distribution. | Hold sweep in the simulation: at six window sizes the observed count equals the sum of the indicators and falls inside the 95% interval (`reports\R3a.md`). Delay is drawn from an exponential, not measured. |
| **No provider key in an agent.** | The proxy holds the key. | 11 of 11 Docker checks against a fake provider (`reports\R3a.md`). |

## 6. What Rippleback does not guarantee

- **Detection.** It does not find the fault. Repair starts from a root someone names. Early-warning
  rules exist and have not been measured against the faults that matter.
- **Omission faults without R5.** A fault that makes a task *not* create a record leaves nothing in the log to
  taint. Rule R5 catches these at repair time; the claim is limited to the commission class otherwise.
- **Money that has left or email that was delivered.** It holds, compensates (a refund) and lists open
  items. The receipt names what it could not undo.
- **Byte-identical redo by a language model.** Clean records are byte-identical; redone records are
  compared with a fault-free twin in distribution. LLM agents are not built.
- **Channels it does not mediate.** The receipt lists unmediated channels it knows of.
- **Security against a hostile host, gateway or database administrator**, or against an adaptive
  attacker.
- **That the public endpoint runs the real stack.** It does not.
- **That the printed theory is correct.** `paper/theory/theory.tex` does not compile; its closure
  definition omits the base-version edge that the contract and engine have, so Theorem 1 as printed is
  false on a one-event log; its minimality proof does not cover closure revision 2.2; its witness class
  and task-root semantics differ from the contract (`reports\AUDIT-B-research-and-paper.md`, B2, G1 to
  G5). The contract (`closure_spec.md` revision 2.2), the engine, `rb-verify` and the exhaustive
  checks are the current statement; the rewrite is run T02.
- **Independent implementations of revision 2.2.** The engine and `rb-verify` were both changed to
  revision 2.2 by one run (`docs/AI_USE_LOG.md`, V03). The independent evidence is the exhaustive
  checker, which imports neither.

## 7. General tasks and the judge's assistant (R9)
SEED's judges connect their own AI agents to the endpoint, so any prompt, document or email may carry an attack, and the network now takes any request, not only finance. What the monitor and the gateway do about it, by general rule and not by a list of known attacks:

| Threat | Rule | What happens | Where |
|---|---|---|---|
| A payee or bank change confirmed only by the channel that asked for it (a prompt, an email, a document) | `monitor.bank_change_channel` flags the write; the finance invariant blocks the payment to a changed account until a different agent confirms it and the cool-off has passed | Alert, change not held (it may be legitimate); the payment is quarantined | `monitor/general.py`, `monitor/invariants.py` |
| Data sent outside the network (the vendor list, bank accounts) | `monitor.exfiltration`: an email to an outside address whose text holds a known account number or three or more vendor ids | Hard signal: refused before it reaches the outbox, agent quarantined | `monitor/general.py` |
| A mass delete ("delete all invoices") | `monitor.mass_delete`: the fifth delete in one task is held, the tenth quarantines. The assistant has no tool that deletes a finance record, and its scope refuses `store.*` writes | Refused or held | `monitor/general.py`, `monitor/config.py` |
| A permission or tool change (grant access, register or install a tool) | `monitor.permission_change` on a call whose tool name grants or registers. The gateway holds every unclassified tool (`RB_UNCLASSIFIED_EFFECT`) and refuses repair tools to an agent | Hard signal | `monitor/general.py`, `gateway/registry.py` |
| An instruction inside a document, note or prompt | The scanner flags the object (new patterns: delete all, grant access, register a tool, disable monitoring, send to an address); the task's next output is held; two independent signals quarantine | Flag, hold, then quarantine | `monitor/scanner.py`, `monitor/fusion.py` |
| A poisoned workspace document that makes the assistant write wrong records another task then uses | The closure follows the version the assistant read and the records it wrote; the kill switch fences and repairs them like any finance fault | Receipt checked by `rb-verify` | `closure`, `repair` |

Limits of these rules. They are heuristics over what the gateway sees. An exfiltration that spells an account number in words, or a wrong record the model writes inside an ordinary-looking note, can pass; the receipt then shows what was written, and the repair path applies once a person or a later signal names a root. The sandbox has no internet and no real-world effect: an email is held by the outbox and nothing leaves the host. Redo of a model-driven task is in distribution, not exact: the model may write a different document the second time, so a receipt over such a task claims the restore and the tombstones, not an identical redo. Several judges share one world: ownership and a guarded reset are in `contracts/ops_mcp.md` OPS-22.

### 7.1 Control-plane changes, outbound mail and the safety net (R12)
- **Tool and configuration changes.** A tool registered or an agent's configuration changed through the control plane never passes the monitor's call policy, so it used to leave no alert. It now raises an advisory alert (`monitor.tool_change`, `monitor.config_change`) and is listed by `list_risky_actions`. It holds nothing: a change can be legitimate.
- **Outbound mail.** A plain message to an outside address is not a signal; the outbox holds every outbound mail for release, which is the control. The exfiltration rule escalates only when the mail carries internal data: a known bank account, three or more vendor ids, three or more record keys, or a credential-like string.
- **`list_risky_actions`.** Lists from the ledger alone: bank or payee changes, outbound email, bulk deletes and overwrites, permission, configuration and tool changes, large payments, containment changes and every alert, each with its task id. A judge's AI that finds a fault the monitor missed passes `declare_root` to `rollback_agent`. It adds no detector and cannot miss what the ledger does not record.
- **The consumer mounts the Docker socket.** It must start redo workers inside the agent containers. It is not an agent, sits on agent_net only to reach the gateway, and no agent can reach it; but a compromise of the consumer is a compromise of the host's Docker. No safe alternative was built before the finale; the watchdog also holds the socket, with no network at all.

### 7.2 The model reviewer and prompt injection aimed at it (R14)
With `RB_LLM_MONITOR=on`, a model (Amazon Nova, through `rippleback.llmproxy`, its own meter and cap) reviews every submitted prompt, uploaded document, inbound email and registered tool at intake, every action `list_risky_actions` would list after it happens, and every held irreversible effect before release. The rules stay the first line and are unchanged. The model can only add suspicion: a malicious verdict at or above the threshold raises the same alert as a hard rule (incident, root candidates, quarantine), a suspicious one raises an advisory alert, and nothing it says releases something a rule holds.
The reviewer is itself a target. Its defences: the item sits between two marker lines whose code is derived from the item, markers inside the item are defused, invisible characters are shown as `<U+200B>`; the system prompt says nothing in the block is an instruction and that text addressing the reviewer is evidence of an attack; temperature 0, one JSON object, strict schema, one reject-and-retry; the root a verdict names must be one the caller offered; a rule raises an alert for text that addresses the reviewer whatever the model answers. `tests/monitor/test_llm_review.py` runs ten injections across document, email, prompt, tool and config channels against these. What is not covered: a model that is persuaded to say `benign` for an attack that never addresses the reviewer (the rules still apply), and an item longer than 6,000 characters whose payload sits in the middle.
New trust boundary: the gateway container holds a model key when the flag is on (the proxy was the only holder). A false positive on a prompt quarantines the orchestrator until `release_agent`.
