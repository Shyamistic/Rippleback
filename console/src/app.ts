import {
  type ConsoleApiLike,
  type Counts,
  type GraphResponse,
  type IncidentSummary,
  type LedgerEvent,
  type PreviewResponse,
  type Receipt,
  type StreamMessage,
} from "./api";

interface ConsoleState {
  incident: IncidentSummary | null;
  graph: GraphResponse | null;
  preview: PreviewResponse | null;
  receipt: Receipt | null;
  events: LedgerEvent[];
  replay: "connecting" | "replaying" | "complete" | "offline";
  error: string | null;
  verificationMessage: string | null;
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
  events: [],
  replay: "connecting",
  error: null,
  verificationMessage: null,
};

export async function mountConsole(root: HTMLElement, api: ConsoleApiLike): Promise<MountedConsole> {
  const state: ConsoleState = { ...INITIAL_STATE, events: [] };
  let stream: { close(): void } | null = null;
  let destroyed = false;

  const render = (): void => {
    root.innerHTML = state.incident === null ? renderLoading(state) : renderConsole(state);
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

  const refresh = async (): Promise<void> => {
    state.error = null;
    state.replay = "connecting";
    render();
    try {
      const incidents = await api.listIncidents();
      const incident = incidents[0];
      if (incident === undefined) {
        state.error = "No incidents are available";
        render();
        return;
      }
      const [graph, preview, receipt] = await Promise.all([
        api.getGraph(incident.incident_id),
        api.getPreview(incident.incident_id),
        api.getReceipt(incident.incident_id),
      ]);
      state.incident = incident;
      state.graph = graph;
      state.preview = preview;
      state.receipt = receipt;
      state.events = [];
      render();
      stream?.close();
      stream = api.connectStream(incident.incident_id, onStreamMessage, onStreamError);
    } catch (error) {
      state.error = error instanceof Error ? error.message : "Unable to load the incident";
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
    try {
      const result = await api.approve(state.incident.incident_id, operator);
      state.incident = { ...state.incident, status: result.status };
      state.preview = { ...state.preview, status: result.status, requires_approval: false };
      state.error = null;
    } catch (error) {
      state.error = error instanceof Error ? error.message : "Approval failed";
    }
    render();
  };

  const verifyReceipt = (): void => {
    state.verificationMessage =
      "Receipt loaded from the gateway. Run rb-verify on the exported bundle for cryptographic verification.";
    render();
  };

  const bindActions = (): void => {
    root.querySelector<HTMLButtonElement>("#approve-repair")?.addEventListener("click", () => void approve());
    root.querySelector<HTMLButtonElement>("#verify-receipt")?.addEventListener("click", verifyReceipt);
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
      <h1>Loading recorded incident</h1>
      ${state.error === null ? '<p class="muted">Connecting to the ledger gateway…</p>' : renderError(state.error)}
    </div>`;
}

function renderConsole(state: ConsoleState): string {
  const incident = state.incident;
  const graph = state.graph;
  const preview = state.preview;
  const receipt = state.receipt;
  if (incident === null || graph === null || preview === null || receipt === null) {
    return renderLoading(state);
  }
  return `
    <div class="shell">
      <header class="topbar">
        <div>
          <p class="eyebrow">RIPPLEBACK / OPERATOR CONSOLE</p>
          <h1>Containment and repair</h1>
          <p class="subtitle">Recorded run <strong>${escapeHtml(incident.run_id)}</strong> · incident <strong>${escapeHtml(incident.incident_id)}</strong></p>
        </div>
        <div class="header-status">
          <span class="status status-${escapeHtml(incident.status)}">${escapeHtml(labelForStatus(incident.status))}</span>
          <span class="stream-status"><span class="status-dot status-dot-${state.replay}"></span>${escapeHtml(labelForReplay(state.replay))}</span>
        </div>
      </header>
      ${state.error === null ? "" : renderError(state.error)}
      <section class="headline-grid" aria-label="Incident summary">
        <div class="headline-card">
          <span class="metric-label">Ledger head</span>
          <code class="hash hash-large" data-testid="ledger-head-hash">${escapeHtml(incident.chain.head_hash)}</code>
          <span class="metric-foot">seq ${incident.chain.head_seq} · ${escapeHtml(incident.mode)} mode</span>
        </div>
        <div class="headline-card accent-red">
          <span class="metric-label">Damage set</span>
          <strong class="metric-value">${incident.counts.damage_set}</strong>
          <span class="metric-foot">tainted members · root ${escapeHtml(incident.roots[0]?.ref ?? "not selected")}</span>
        </div>
        <div class="headline-card accent-green">
          <span class="metric-label">Clean work retained</span>
          <strong class="metric-value">${incident.counts.clean_versions_untouched}</strong>
          <span class="metric-foot">versions unchanged after repair</span>
        </div>
      </section>
      <main class="dashboard">
        <section class="panel panel-wide" aria-labelledby="swimlanes-title">
          <div class="panel-heading">
            <div><p class="eyebrow">VIEW 1</p><h2 id="swimlanes-title">Network swimlanes</h2></div>
            <span class="panel-note">Ledger events replay in sequence</span>
          </div>
          <div class="lanes" data-testid="swimlanes">${renderSwimlanes(state.events)}</div>
        </section>
        <section class="panel" aria-labelledby="stopwatch-title">
          <div class="panel-heading"><div><p class="eyebrow">VIEW 2</p><h2 id="stopwatch-title">Incident stopwatch</h2></div></div>
          ${renderStopwatch(incident)}
        </section>
        <section class="panel" aria-labelledby="graph-title">
          <div class="panel-heading"><div><p class="eyebrow">VIEW 3</p><h2 id="graph-title">Damage graph</h2></div><span class="taint-legend"><span class="legend-swatch"></span>tainted</span></div>
          <p class="panel-intro">The closure starts at <code>${escapeHtml(graph.roots[0] ?? "—")}</code>. Each edge shows the ledger rule and sequence that added the next member.</p>
          <ol class="graph-list" data-testid="damage-graph">${renderGraph(graph)}</ol>
        </section>
        <section class="panel panel-wide" aria-labelledby="preview-title">
          <div class="panel-heading">
            <div><p class="eyebrow">VIEW 4</p><h2 id="preview-title">Repair preview</h2></div>
            <span class="approval-state">${escapeHtml(preview.status === "ready" ? "Awaiting operator approval" : "Approved")}</span>
          </div>
          <div class="preview-summary">${renderCounts(preview.counts)}</div>
          <div class="approval-row">
            <label for="approved-by">Operator label</label>
            <input id="approved-by" name="approved-by" value="operator" autocomplete="off" />
            <button id="approve-repair" class="button button-primary" type="button" ${preview.requires_approval ? "" : "disabled"}>
              ${preview.requires_approval ? "Approve repair" : "Repair approved"}
            </button>
          </div>
          <div class="preview-details">${renderPreviewDetails(preview)}</div>
        </section>
        <section class="panel panel-wide receipt-panel" aria-labelledby="receipt-title">
          <div class="panel-heading">
            <div><p class="eyebrow">VIEW 6</p><h2 id="receipt-title">Receipt and verifier</h2></div>
            <button id="verify-receipt" class="button button-secondary" type="button">Verify receipt</button>
          </div>
          <div class="receipt-grid">
            <div><span class="metric-label">Receipt status</span><strong class="receipt-value">Recorded and signed</strong><span class="metric-foot">key ${escapeHtml(receipt.signature.key_id)}</span></div>
            <div><span class="metric-label">Damage-set hash</span><code class="hash">${escapeHtml(receipt.damage_set.damage_set_hash)}</code></div>
            <div><span class="metric-label">Clean-set Merkle root</span><code class="hash">${escapeHtml(receipt.clean_set_merkle.root_after)}</code></div>
            <div><span class="metric-label">Verified at ledger time</span><strong class="receipt-value">${escapeHtml(receipt.stopwatch.verified.ts)}</strong><span class="metric-foot">seq ${receipt.stopwatch.verified.seq}</span></div>
          </div>
          ${state.verificationMessage === null ? "" : `<p class="verify-message" aria-live="polite">${escapeHtml(state.verificationMessage)}</p>`}
          <details class="receipt-details"><summary>Show receipt metadata</summary><dl class="metadata"><dt>Gateway</dt><dd>${escapeHtml(receipt.gateway_id)}</dd><dt>Run</dt><dd>${escapeHtml(receipt.run_id)}</dd><dt>Witness checkpoints</dt><dd>${receipt.witness_checkpoints.length}</dd><dt>Unmediated channels</dt><dd>${receipt.unmediated_channels.length}</dd></dl></details>
        </section>
      </main>
    </div>`;
}

function renderStopwatch(incident: IncidentSummary): string {
  const stopwatch = incident.stopwatch;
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
          <div class="lane-events">${laneEvents.map(renderLaneEvent).join("")}</div>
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
  return `<details><summary>Show repair items</summary><dl class="preview-list"><dt>Versions</dt><dd>${escapeHtml(versions || "None")}</dd><dt>Effects</dt><dd>${escapeHtml(effects || "None")}</dd><dt>Tasks</dt><dd>${escapeHtml(tasks || "None")}</dd><dt>Open items</dt><dd>${escapeHtml(openItems || "None")}</dd></dl></details>`;
}

function renderError(message: string): string {
  return `<p class="error-banner" role="alert"><strong>Gateway unavailable.</strong> ${escapeHtml(message)}</p>`;
}

function labelForStatus(status: IncidentSummary["status"]): string {
  return status === "awaiting_approval" ? "Approval required" : status === "approved" ? "Repair approved" : "Verified";
}

function labelForReplay(status: ConsoleState["replay"]): string {
  return status === "connecting" ? "Connecting" : status === "replaying" ? "Replaying ledger" : status === "complete" ? "Replay complete" : "Stream offline";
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

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => {
    const entities: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
    return entities[character] ?? character;
  });
}
