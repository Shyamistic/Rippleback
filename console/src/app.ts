import {
  type BaselinesResponse,
  type ConsoleApiLike,
  type ContainmentResponse,
  type Counts,
  type GraphResponse,
  type HealthResponse,
  type IncidentSummary,
  type LedgerEvent,
  type PreviewResponse,
  type Receipt,
  type StreamMessage,
  type VerifyResult,
} from "./api";
import {
  escapeHtml,
  phaseIndex,
  renderAlert,
  renderComparison,
  renderContainment,
  renderGraphSvg,
  renderPhases,
  renderRepairProgress,
  renderTimeline,
  renderVerify,
} from "./views";

interface ConsoleState {
  incident: IncidentSummary | null;
  graph: GraphResponse | null;
  preview: PreviewResponse | null;
  receipt: Receipt | null;
  baselines: BaselinesResponse | null;
  health: HealthResponse | null;
  containment: ContainmentResponse | null;
  verification: VerifyResult | null;
  events: LedgerEvent[];
  replay: "connecting" | "replaying" | "complete" | "offline";
  error: string | null;
  verificationMessage: string | null;
  busy: string | null;
}

export interface MountedConsole {
  refresh(): Promise<void>;
  destroy(): void;
}

const INITIAL_STATE: ConsoleState = {
  incident: null,
  graph: null,
  preview: null,
  receipt: null,
  baselines: null,
  health: null,
  containment: null,
  verification: null,
  events: [],
  replay: "connecting",
  error: null,
  verificationMessage: null,
  busy: null,
};

const LANE_EVENTS_SHOWN = 60;

export async function mountConsole(root: HTMLElement, api: ConsoleApiLike): Promise<MountedConsole> {
  const state: ConsoleState = { ...INITIAL_STATE, events: [] };
  let stream: { close(): void } | null = null;
  let destroyed = false;
  let reloading = false;
  let reloadAgain = false;

  const render = (): void => {
    const label = root.querySelector<HTMLInputElement>("#approved-by")?.value;
    root.innerHTML = state.incident === null ? renderLoading(state) : renderConsole(state, api);
    const field = root.querySelector<HTMLInputElement>("#approved-by");
    if (field !== null && label !== undefined) field.value = label;
    bindActions();
  };

  const onStreamMessage = (message: StreamMessage): void => {
    if (destroyed) return;
    if (message.type === "replay_started") {
      state.replay = "replaying";
      state.events = [];
    } else if (message.type === "event") {
      if (!state.events.some((event) => event.seq === message.event.seq)) {
        state.events = [...state.events, message.event];
      }
    } else if (message.type === "replay_complete") {
      state.replay = "complete";
    } else if (message.type === "state") {
      void reload();
      return;
    } else if (message.type === "approval" && state.incident !== null) {
      state.incident = { ...state.incident, status: message.status };
      if (state.preview !== null) {
        state.preview = { ...state.preview, status: "approved", requires_approval: false };
      }
    }
    render();
  };

  const onStreamError = (error: Error): void => {
    if (destroyed) return;
    state.replay = "offline";
    state.error = error.message;
    render();
  };

  /** Read every REST view again. The stream tells the console when something changed. */
  const load = async (): Promise<boolean> => {
    const incidents = await api.listIncidents();
    const incident = incidents.find((candidate) => candidate.incident_id === state.incident?.incident_id) ?? incidents[0];
    if (incident === undefined) {
      state.error = "No incidents are available";
      render();
      return false;
    }
    const id = incident.incident_id;
    const [graph, preview, receipt, baselines, containment, health] = await Promise.allSettled([
      api.getGraph(id),
      api.getPreview(id),
      api.getReceipt(id),
      api.getBaselines(id),
      api.getContainment?.() ?? Promise.resolve(null),
      state.health === null ? (api.getHealth?.() ?? Promise.resolve(null)) : Promise.resolve(state.health),
    ]);
    if (graph.status === "rejected") throw graph.reason;
    if (preview.status === "rejected") throw preview.reason;
    if (receipt.status === "rejected" && api.getHealth === undefined) throw receipt.reason;
    state.incident = incident;
    state.graph = graph.value;
    state.preview = preview.value;
    state.receipt = receipt.status === "fulfilled" ? receipt.value : null;
    state.baselines = baselines.status === "fulfilled" ? baselines.value : null;
    state.containment = containment.status === "fulfilled" ? containment.value : null;
    state.health = health.status === "fulfilled" ? health.value : state.health;
    return true;
  };

  const reload = async (): Promise<void> => {
    if (reloading) {
      reloadAgain = true;
      return;
    }
    reloading = true;
    try {
      do {
        reloadAgain = false;
        state.error = null;
        await load();
        render();
      } while (reloadAgain && !destroyed);
    } catch (error) {
      state.error = error instanceof Error ? error.message : "Unable to load the incident";
      render();
    } finally {
      reloading = false;
    }
  };

  const refresh = async (): Promise<void> => {
    state.error = null;
    state.replay = "connecting";
    render();
    try {
      if (!(await load())) return;
      state.events = [];
      render();
      stream?.close();
      stream = api.connectStream(state.incident?.incident_id ?? "", onStreamMessage, onStreamError);
    } catch (error) {
      state.error = error instanceof Error ? error.message : "Unable to load the incident";
      render();
    }
  };

  /** Run one operator control; the console API's refusal is shown as it was written. */
  const act = async (name: string, work: () => Promise<unknown>): Promise<void> => {
    state.busy = name;
    state.error = null;
    render();
    let refusal: string | null = null;
    try {
      await work();
    } catch (error) {
      refusal = error instanceof Error ? error.message : `${name} failed`;
    }
    state.busy = null;
    await reload();
    if (refusal !== null) {
      state.error = refusal;
      render();
    }
  };

  const approve = async (): Promise<void> => {
    if (state.incident === null || state.preview === null) return;
    const button = root.querySelector<HTMLButtonElement>("#approve-repair");
    if (button !== null) {
      button.disabled = true;
      button.textContent = "Approving…";
    }
    const operator = root.querySelector<HTMLInputElement>("#approved-by")?.value.trim() || "operator";
    const incidentId = state.incident.incident_id;
    try {
      const result = await api.approve(incidentId, operator);
      state.incident = { ...state.incident, status: result.status, approval: result };
      state.preview = { ...state.preview, status: result.status, requires_approval: false };
      state.error = null;
      if (api.execute !== undefined) {
        render();
        await api.execute(incidentId);
        await reload();
        return;
      }
    } catch (error) {
      state.error = error instanceof Error ? error.message : "Approval failed";
    }
    render();
  };

  const verify = async (): Promise<void> => {
    if (state.incident === null) return;
    const incidentId = state.incident.incident_id;
    if (api.verify === undefined) {
      state.verificationMessage =
        "Receipt loaded from the gateway. Run rb-verify on the exported bundle for cryptographic verification.";
      render();
      return;
    }
    await act("verify", async () => {
      state.verification = (await api.verify?.(incidentId)) ?? null;
    });
  };

  const bindActions = (): void => {
    const on = (selector: string, handler: () => void): void =>
      root.querySelector<HTMLButtonElement>(selector)?.addEventListener("click", handler);
    const incident = state.incident;
    const agent = incident?.agent_id ?? "";
    on("#approve-repair", () => void approve());
    on("#verify-receipt", () => void verify());
    on("#run-verify", () => void verify());
    on("#quarantine-agent", () => void act("quarantine", async () => api.quarantine?.(agent)));
    on("#release-agent", () => void act("release", async () => api.release?.(agent)));
    on("#contain-incident", () => void act("contain", async () => api.contain?.(incident?.incident_id ?? "")));
    on("#execute-repair", () => void act("execute", async () => api.execute?.(incident?.incident_id ?? "")));
  };

  render();
  await refresh();

  return {
    refresh,
    destroy: () => {
      destroyed = true;
      stream?.close();
      stream = null;
    },
  };
}

function renderLoading(state: ConsoleState): string {
  return `
    <div class="shell shell-loading">
      <p class="eyebrow">RIPPLEBACK / OPERATOR CONSOLE</p>
      <h1>Loading incident</h1>
      ${state.error === null ? '<p class="muted">Connecting to the ledger gateway…</p>' : renderError(state.error)}
    </div>`;
}

function renderConsole(state: ConsoleState, api: ConsoleApiLike): string {
  const incident = state.incident;
  const graph = state.graph;
  const preview = state.preview;
  if (incident === null || graph === null || preview === null) {
    return renderLoading(state);
  }
  const receipt = state.receipt;
  const finished = phaseIndex(incident.status) >= 4;
  const live = api.getHealth !== undefined;
  const counts = incident.counts_source === "receipt" && finished ? incident.counts : preview.counts;
  const subtitle = live ? "Live incident" : "Recorded run";
  return `
    <div class="shell">
      <header class="topbar">
        <div>
          <p class="eyebrow">RIPPLEBACK / OPERATOR CONSOLE</p>
          <h1>Containment and repair</h1>
          <p class="subtitle">${subtitle} <strong>${escapeHtml(incident.run_id || incident.gateway_id)}</strong> · incident <strong>${escapeHtml(incident.incident_id)}</strong></p>
        </div>
        <div class="header-status">
          <span class="status status-${escapeHtml(incident.status)}">${escapeHtml(labelForStatus(incident.status))}</span>
          <span class="stream-status"><span class="status-dot status-dot-${state.replay}"></span>${escapeHtml(labelForReplay(state.replay))}</span>
        </div>
      </header>
      ${state.health === null ? "" : `<p class="backend-note backend-${escapeHtml(state.health.backend)}" data-testid="backend-note"><strong>${state.health.backend === "simulation" ? "Simulation." : "Real stack."}</strong> ${escapeHtml(state.health.note)}</p>`}
      ${state.error === null ? "" : renderError(state.error)}
      ${renderPhases(incident.status)}
      <section class="headline-grid" aria-label="Incident summary">
        <div class="headline-card">
          <span class="metric-label">Ledger head</span>
          <code class="hash hash-large" data-testid="ledger-head-hash">${escapeHtml(incident.chain.head_hash)}</code>
          <span class="metric-foot">seq ${incident.chain.head_seq} · ${escapeHtml(incident.mode)} mode</span>
        </div>
        <div class="headline-card accent-red">
          <span class="metric-label">Damage set</span>
          <strong class="metric-value">${counts.damage_set}</strong>
          <span class="metric-foot">tainted members · root ${escapeHtml(incident.roots[0]?.ref ?? "not selected")}</span>
        </div>
        <div class="headline-card accent-green">
          <span class="metric-label">Clean work retained</span>
          <strong class="metric-value">${incident.counts_source === "plan" && !finished ? "after repair" : incident.counts.clean_versions_untouched}</strong>
          <span class="metric-foot">versions unchanged after repair</span>
        </div>
      </section>
      <main class="dashboard">
        <section class="panel" aria-labelledby="alert-title">
          <div class="panel-heading"><div><p class="eyebrow">ALERT</p><h2 id="alert-title">Alert and root</h2></div></div>
          ${renderAlert(incident)}
        </section>
        <section class="panel" aria-labelledby="timeline-title">
          <div class="panel-heading"><div><p class="eyebrow">LIVE</p><h2 id="timeline-title">Incident timeline</h2></div><span class="panel-note">Ledger time</span></div>
          ${renderTimeline(state.events, state.verification)}
        </section>
        <section class="panel panel-wide" aria-labelledby="swimlanes-title">
          <div class="panel-heading">
            <div><p class="eyebrow">NETWORK</p><h2 id="swimlanes-title">Network swimlanes</h2></div>
            <span class="panel-note">Ledger events in sequence</span>
          </div>
          <div class="lanes" data-testid="swimlanes">${renderSwimlanes(state.events)}</div>
        </section>
        <section class="panel panel-wide" aria-labelledby="graph-title">
          <div class="panel-heading"><div><p class="eyebrow">DAMAGE</p><h2 id="graph-title">Damage graph</h2></div><span class="taint-legend"><span class="legend-swatch"></span>tainted</span></div>
          <p class="panel-intro">The closure starts at <code>${escapeHtml(graph.roots[0] ?? "—")}</code>. Each edge is the ledger rule and sequence that added the next member.</p>
          <div class="graph-scroll">${renderGraphSvg(graph)}</div>
          <details class="graph-details"><summary>Show the members as a list</summary><ol class="graph-list" data-testid="damage-graph">${renderGraph(graph)}</ol></details>
        </section>
        <section class="panel" aria-labelledby="contain-title">
          <div class="panel-heading"><div><p class="eyebrow">CONTAINMENT</p><h2 id="contain-title">Containment state</h2></div></div>
          ${live ? renderContainment(incident, state.containment, api.contain !== undefined, preview.requires_approval) : '<p class="muted">Containment controls need a live backend.</p>'}
        </section>
        <section class="panel" aria-labelledby="progress-title">
          <div class="panel-heading"><div><p class="eyebrow">REPAIR</p><h2 id="progress-title">Repair progress</h2></div></div>
          ${live ? renderRepairProgress(incident, preview.steps?.length ?? 0, state.events, api.execute !== undefined) : '<p class="muted">Repair progress needs a live backend.</p>'}
        </section>
        <section class="panel panel-wide" aria-labelledby="preview-title">
          <div class="panel-heading">
            <div><p class="eyebrow">PLAN</p><h2 id="preview-title">Repair preview</h2></div>
            <span class="approval-state">${escapeHtml(preview.status === "ready" ? "Awaiting operator approval" : "Approved")}</span>
          </div>
          <div class="preview-summary">${renderCounts(counts)}</div>
          ${preview.counts_source === "plan" && !finished ? '<p class="step-meta">Counts come from the plan. The receipt holds the executed counts.</p>' : ""}
          <div class="approval-row">
            <label for="approved-by">Operator label</label>
            <input id="approved-by" name="approved-by" value="operator" autocomplete="off" />
            <button id="approve-repair" class="button button-primary" type="button" ${preview.requires_approval ? "" : "disabled"}>
              ${preview.requires_approval ? "Approve repair" : "Repair approved"}
            </button>
          </div>
          ${incident.approval === undefined || incident.approval === null ? "" : `<p class="step-meta" data-testid="approval-time">Approved by ${escapeHtml(incident.approval.approved_by)} at ledger time <time datetime="${escapeHtml(incident.approval.approved_at)}">${escapeHtml(incident.approval.approved_at)}</time> · approval event seq ${incident.approval.approval_event.seq}</p>`}
          <div class="preview-details">${renderPreviewDetails(preview)}</div>
        </section>
        <section class="panel" aria-labelledby="stopwatch-title">
          <div class="panel-heading"><div><p class="eyebrow">STOPWATCH</p><h2 id="stopwatch-title">Incident stopwatch</h2></div></div>
          ${renderStopwatch(incident)}
        </section>
        <section class="panel receipt-panel" aria-labelledby="receipt-title">
          <div class="panel-heading">
            <div><p class="eyebrow">RECEIPT</p><h2 id="receipt-title">Receipt and verifier</h2></div>
            ${live ? "" : '<button id="verify-receipt" class="button button-secondary" type="button">Verify receipt</button>'}
          </div>
          ${receipt === null ? '<p class="muted">The receipt is built when the repair finishes.</p>' : renderReceipt(receipt, finished || !live)}
          ${state.verificationMessage === null ? "" : `<p class="verify-message" aria-live="polite">${escapeHtml(state.verificationMessage)}</p>`}
          ${live ? renderVerify(state.verification, api.verify !== undefined, finished, state.busy === "verify") : ""}
        </section>
        <section class="panel panel-wide" aria-labelledby="comparison-title">
          <div class="panel-heading"><div><p class="eyebrow">BASELINES</p><h2 id="comparison-title">Rippleback, B1 and B2 on the same incident</h2></div><span class="panel-note">Executed strategies, not estimates</span></div>
          ${renderComparison(state.baselines)}
        </section>
      </main>
    </div>`;
}

function renderReceipt(receipt: Receipt, final: boolean): string {
  return `<div class="receipt-grid">
    <div><span class="metric-label">Receipt status</span><strong class="receipt-value">${final ? "Recorded and signed" : "Draft: gated steps pending"}</strong><span class="metric-foot">key ${escapeHtml(receipt.signature.key_id)}</span></div>
    <div><span class="metric-label">Damage-set hash</span><code class="hash">${escapeHtml(receipt.damage_set.damage_set_hash)}</code></div>
    <div><span class="metric-label">Clean-set Merkle root</span><code class="hash">${escapeHtml(receipt.clean_set_merkle.root_after)}</code></div>
    <div><span class="metric-label">Verified at ledger time</span><strong class="receipt-value">${escapeHtml(receipt.stopwatch.verified.ts)}</strong><span class="metric-foot">seq ${receipt.stopwatch.verified.seq}</span></div>
  </div>
  <details class="receipt-details"><summary>Show receipt metadata</summary><dl class="metadata"><dt>Gateway</dt><dd>${escapeHtml(receipt.gateway_id)}</dd><dt>Run</dt><dd>${escapeHtml(receipt.run_id)}</dd><dt>Witness checkpoints</dt><dd>${receipt.witness_checkpoints.length}</dd><dt>Unmediated channels</dt><dd>${receipt.unmediated_channels.length}</dd></dl></details>`;
}

function renderStopwatch(incident: IncidentSummary): string {
  const stopwatch = incident.stopwatch;
  if (stopwatch === null) {
    return '<p class="muted" data-testid="stopwatch">The stopwatch points come from the receipt, after the repair.</p>';
  }
  const points = [
    { label: "Onset", point: stopwatch.onset, delta: null },
    { label: "Identified", point: stopwatch.identified, delta: `${stopwatch.identify_seconds} s from onset` },
    { label: "Contained / fenced", point: stopwatch.fenced, delta: `${stopwatch.contain_seconds} s from onset` },
    { label: "Repaired", point: stopwatch.repaired, delta: `${stopwatch.repair_seconds} s from onset` },
    { label: "Verified", point: stopwatch.verified, delta: "receipt built at ledger time" },
  ];
  return `<ol class="stopwatch" data-testid="stopwatch">${points
    .map(
      ({ label, point, delta }) => `
        <li class="stopwatch-step">
          <span class="stopwatch-marker" aria-hidden="true"></span>
          <div><strong>${escapeHtml(label)}</strong><time datetime="${escapeHtml(point.ts)}">${escapeHtml(point.ts)}</time><span class="step-meta">ledger seq ${point.seq}${delta === null ? "" : ` · ${escapeHtml(delta)}`}</span></div>
        </li>`,
    )
    .join("")}</ol>`;
}

function renderSwimlanes(events: LedgerEvent[]): string {
  if (events.length === 0) {
    return '<p class="empty-state">Waiting for the first ledger event…</p>';
  }
  const lanes = new Map<string, LedgerEvent[]>();
  for (const event of events) {
    const lane = event.agent_id ?? "gateway";
    const laneEvents = lanes.get(lane) ?? [];
    laneEvents.push(event);
    lanes.set(lane, laneEvents);
  }
  return [...lanes.entries()]
    .map(
      ([agent, laneEvents]) => `
        <article class="lane">
          <div class="lane-label"><span class="agent-avatar">${escapeHtml(agent.slice(0, 2).toUpperCase())}</span><strong>${escapeHtml(agent)}</strong><span class="lane-live">${laneEvents[laneEvents.length - 1]?.kind ?? "—"}</span></div>
          <div class="lane-events">${laneEvents.slice(-LANE_EVENTS_SHOWN).map(renderLaneEvent).join("")}</div>
        </article>`,
    )
    .join("");
}

function renderLaneEvent(event: LedgerEvent): string {
  const tone = eventTone(event.kind);
  const task = event.task_id === null || event.task_id === undefined ? "system" : event.task_id;
  return `<div class="lane-event event-${tone}" title="ledger sequence ${event.seq}"><span class="event-kind">${escapeHtml(event.kind.replaceAll("_", " "))}</span><span class="event-seq">#${event.seq}</span><time datetime="${escapeHtml(event.ts)}">${escapeHtml(shortTime(event.ts))}</time><span class="event-task">${escapeHtml(task)}</span></div>`;
}

function renderGraph(graph: GraphResponse): string {
  return graph.nodes
    .map(
      (node, index) => `
        <li class="graph-item">
          <div class="graph-node ${node.tainted ? "tainted" : ""}">
            <div class="graph-node-title"><span class="graph-index">${index + 1}</span><code>${escapeHtml(node.ref)}</code><span class="node-kind">${escapeHtml(node.kind)}</span></div>
            <div class="graph-node-meta"><span class="rule-chip">${escapeHtml(node.rule)}${node.refinement === undefined ? "" : ` · ${escapeHtml(node.refinement)}`}</span>${node.via === null ? '<span class="via">root</span>' : `<span class="via">via ${escapeHtml(node.via.from)} · ledger seq ${node.via.event_seq}</span>`}</div>
          </div>
        </li>`,
    )
    .join("");
}

function renderCounts(counts: Counts): string {
  const cards = [
    ["Damage set", counts.damage_set, "members"],
    ["Restore", counts.restored, "versions"],
    ["Re-derive", counts.rederived, "versions"],
    ["Cancel", counts.effects_cancelled, "effects"],
    ["Compensate", counts.effects_compensated, "effects"],
    ["Redo", counts.tasks_redone, "tasks"],
    ["Open items", counts.open_items, "needs action"],
    ["Keep", counts.clean_versions_untouched, "clean versions"],
  ] as const;
  return `<div class="count-grid">${cards.map(([label, value, suffix]) => `<div class="count-card"><span>${escapeHtml(label)}</span><strong>${value}</strong><small>${escapeHtml(suffix)}</small></div>`).join("")}</div>`;
}

function renderPreviewDetails(preview: PreviewResponse): string {
  const versions = preview.restored_versions.map((item) => `${item.mode}: ${item.record_key} → ${item.result_version}`).join("; ");
  const effects = preview.effects.map((item) => `${item.action}: ${item.ref}`).join("; ");
  const tasks = preview.tasks.map((item) => `${item.disposition}: ${item.ref}`).join("; ");
  const openItems = preview.open_items.map((item) => `${item.ref}: ${item.proposed_action}`).join("; ");
  const steps = (preview.steps ?? [])
    .map((step) => `${step.kind}: ${step.target}${step.needs_approval ? " (needs approval)" : ""}`)
    .join("; ");
  return `<details><summary>Show repair items</summary><dl class="preview-list"><dt>Plan steps</dt><dd>${escapeHtml(steps || "None")}</dd><dt>Versions</dt><dd>${escapeHtml(versions || "None")}</dd><dt>Effects</dt><dd>${escapeHtml(effects || "None")}</dd><dt>Tasks</dt><dd>${escapeHtml(tasks || "None")}</dd><dt>Open items</dt><dd>${escapeHtml(openItems || "None")}</dd></dl></details>`;
}

function renderError(message: string): string {
  return `<p class="error-banner" role="alert"><strong>Not done.</strong> ${escapeHtml(message)}</p>`;
}

function labelForStatus(status: IncidentSummary["status"]): string {
  const labels: Record<IncidentSummary["status"], string> = {
    open: "Alert: not contained",
    contained: "Contained",
    awaiting_approval: "Approval required",
    approved: "Repair approved",
    repairing: "Repairing",
    repaired: "Repaired",
    verified: "Verified",
  };
  return labels[status];
}

function labelForReplay(status: ConsoleState["replay"]): string {
  return status === "connecting" ? "Connecting" : status === "replaying" ? "Replaying ledger" : status === "complete" ? "Live" : "Stream offline";
}

function eventTone(kind: LedgerEvent["kind"]): "read" | "write" | "effect" | "alert" | "repair" | "neutral" {
  if (kind === "read" || kind === "predicate_read") return "read";
  if (kind === "write") return "write";
  if (kind.startsWith("effect_")) return "effect";
  if (kind === "alert" || kind === "fence") return "alert";
  if (kind === "repair_step") return "repair";
  return "neutral";
}

function shortTime(timestamp: string): string {
  return timestamp.split("T")[1]?.replace("Z", "") ?? timestamp;
}
