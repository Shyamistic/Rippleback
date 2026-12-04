import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { WebSocket, WebSocketServer } from "ws";
import type {
  ApprovalResponse,
  BaselinesResponse,
  GraphResponse,
  IncidentSummary,
  LedgerEvent,
  PreviewResponse,
  Receipt,
  ReplayComplete,
  ReplayEvent,
  ReplayStarted,
} from "./api";

const HERE = dirname(fileURLToPath(import.meta.url));
const EVENTS_FIXTURE = resolve(HERE, "../../contracts/fixtures/events/incident_inc_0007.json");
const RECEIPT_FIXTURE = resolve(HERE, "../../contracts/fixtures/receipt/receipt_inc_0007.json");
const DEFAULT_PORT = 5176;
const DEFAULT_REPLAY_DELAY_MS = 180;

export interface FakeServerHandle {
  port: number;
  close(): Promise<void>;
}

export interface RecordedRun {
  readonly events: LedgerEvent[];
  readonly receipt: Receipt;
  summary(): IncidentSummary;
  graph(): GraphResponse;
  preview(): PreviewResponse;
  baselines(): BaselinesResponse;
  approve(approvedBy: string): ApprovalResponse;
  replay(socket: WebSocket, delayMs: number): void;
}

export function createRecordedRun(
  events: LedgerEvent[] = loadEvents(),
  receipt: Receipt = loadReceipt(),
): RecordedRun {
  let approval: ApprovalResponse | null = null;

  const summary = (): IncidentSummary => ({
    incident_id: receipt.incident_id,
    run_id: receipt.run_id,
    gateway_id: receipt.gateway_id,
    mode: receipt.mode,
    status: approval === null ? "awaiting_approval" : "approved",
    log_range: receipt.log_range,
    chain: receipt.chain,
    roots: receipt.roots,
    stopwatch: receipt.stopwatch,
    counts: receipt.counts,
  });

  const graph = (): GraphResponse => {
    const nodes = receipt.damage_set.members.map((member) => {
      const separator = member.ref.indexOf(":");
      return {
        ref: member.ref,
        label: separator < 0 ? member.ref : member.ref.slice(separator + 1),
        kind: separator < 0 ? "object" : member.ref.slice(0, separator),
        tainted: true,
        rule: member.rule,
        ...(member.refinement === undefined ? {} : { refinement: member.refinement }),
        via: member.via,
      };
    });
    return {
      incident_id: receipt.incident_id,
      roots: receipt.roots.map((root) => root.ref),
      nodes,
      edges: receipt.damage_set.members.flatMap((member) =>
        member.via === null
          ? []
          : [{ from: member.via.from, to: member.ref, rule: member.rule, event_seq: member.via.event_seq }],
      ),
      head_seq: receipt.chain.head_seq,
      head_hash: receipt.chain.head_hash,
    };
  };

  const preview = (): PreviewResponse => ({
    incident_id: receipt.incident_id,
    status: approval === null ? "ready" : "approved",
    requires_approval: approval === null,
    counts: receipt.counts,
    restored_versions: receipt.restored_versions,
    effects: receipt.effects,
    tasks: receipt.tasks,
    open_items: receipt.open_items,
    ledger_head: { seq: receipt.chain.head_seq, hash: receipt.chain.head_hash },
  });

  return {
    events,
    receipt,
    summary,
    graph,
    preview,
    baselines: () => ({ incident_id: receipt.incident_id, baselines: [] }),
    approve: (approvedBy: string): ApprovalResponse => {
      const name = approvedBy.trim();
      if (name.length === 0) throw new Error("approved_by is required");
      const recorded = recordedApproval(events, receipt.incident_id);
      approval ??= {
        incident_id: receipt.incident_id,
        status: "approved",
        approved_by: name,
        approved_at: recorded.ts,
        approval_event: { seq: recorded.seq, hash: recorded.hash ?? "" },
        ledger_head: { seq: receipt.chain.head_seq, hash: receipt.chain.head_hash },
      };
      return approval;
    },
    replay: (socket: WebSocket, delayMs: number): void => {
      const replayId = `replay_${receipt.incident_id}_1`;
      const started: ReplayStarted = {
        type: "replay_started",
        incident_id: receipt.incident_id,
        replay_id: replayId,
        from_seq: receipt.log_range.from_seq,
        to_seq: receipt.log_range.to_seq,
        started_at: receipt.stopwatch.onset.ts,
        head_seq: receipt.chain.head_seq,
        head_hash: receipt.chain.head_hash,
      };
      socket.send(JSON.stringify(started));
      let index = 0;
      let timer: NodeJS.Timeout | undefined;
      const sendNext = (): void => {
        if (socket.readyState !== WebSocket.OPEN) return;
        const event = events[index];
        if (event !== undefined) {
          const message: ReplayEvent = { type: "event", incident_id: receipt.incident_id, replay_id: replayId, event };
          socket.send(JSON.stringify(message));
          index += 1;
          timer = setTimeout(sendNext, Math.max(0, delayMs));
          return;
        }
        const complete: ReplayComplete = {
          type: "replay_complete",
          incident_id: receipt.incident_id,
          replay_id: replayId,
          completed_at: receipt.stopwatch.verified.ts,
          head_seq: receipt.chain.head_seq,
          head_hash: receipt.chain.head_hash,
        };
        socket.send(JSON.stringify(complete));
      };
      socket.once("close", () => {
        if (timer !== undefined) clearTimeout(timer);
      });
      sendNext();
    },
  };
}

export async function startRecordedRunServer(
  port = DEFAULT_PORT,
  run = createRecordedRun(),
  replayDelayMs = DEFAULT_REPLAY_DELAY_MS,
): Promise<FakeServerHandle> {
  const httpServer = createServer((request, response) => {
    void handleRequest(request, response, run);
  });
  const websocketServer = new WebSocketServer({ noServer: true });
  httpServer.on("upgrade", (request, socket, head) => {
    const url = new URL(request.url ?? "/", `http://${request.headers.host ?? "localhost"}`);
    if (url.pathname !== "/stream") {
      socket.destroy();
      return;
    }
    websocketServer.handleUpgrade(request, socket, head, (client) => {
      websocketServer.emit("connection", client, request);
    });
  });
  websocketServer.on("connection", (socket, request) => {
    const url = new URL(request.url ?? "/stream", `http://${request.headers.host ?? "localhost"}`);
    const incidentId = url.searchParams.get("incident_id");
    if (incidentId !== run.receipt.incident_id) {
      socket.close(1008, "Unknown incident");
      return;
    }
    run.replay(socket, replayDelayMs);
  });

  await new Promise<void>((resolveListen, rejectListen) => {
    httpServer.once("error", rejectListen);
    httpServer.listen(port, "127.0.0.1", () => resolveListen());
  });
  return {
    port,
    close: () => closeServer(httpServer, websocketServer),
  };
}

async function handleRequest(request: IncomingMessage, response: ServerResponse, run: RecordedRun): Promise<void> {
  const url = new URL(request.url ?? "/", `http://${request.headers.host ?? "localhost"}`);
  const path = url.pathname.replace(/^\/api(?=\/|$)/, "") || "/";
  try {
    if (request.method === "GET" && path === "/incidents") {
      sendJson(response, 200, { incidents: [run.summary()] });
      return;
    }
    const graphMatch = path.match(/^\/incidents\/([^/]+)\/graph$/);
    if (request.method === "GET" && graphMatch !== null) {
      ensureIncident(decodeURIComponent(graphMatch[1] ?? ""), run);
      sendJson(response, 200, run.graph());
      return;
    }
    if (request.method === "GET" && path === "/preview") {
      ensureIncident(url.searchParams.get("incident_id"), run);
      sendJson(response, 200, run.preview());
      return;
    }
    if (request.method === "POST" && path === "/approve") {
      const body = await readJson(request);
      if (!isRecord(body) || typeof body.incident_id !== "string" || typeof body.approved_by !== "string") {
        sendError(response, 400, "INVALID_APPROVAL", "incident_id and approved_by are required");
        return;
      }
      ensureIncident(body.incident_id, run);
      const approval = run.approve(body.approved_by);
      sendJson(response, 200, approval);
      return;
    }
    if (request.method === "GET" && path === "/receipt") {
      ensureIncident(url.searchParams.get("incident_id"), run);
      sendJson(response, 200, run.receipt);
      return;
    }
    const baselineMatch = path.match(/^\/baselines\/([^/]+)$/);
    if (request.method === "GET" && baselineMatch !== null) {
      ensureIncident(decodeURIComponent(baselineMatch[1] ?? ""), run);
      sendJson(response, 200, run.baselines());
      return;
    }
    sendError(response, 404, "NOT_FOUND", "Console API route was not found");
  } catch (error) {
    if (error instanceof IncidentNotFoundError) {
      sendError(response, 404, "INCIDENT_NOT_FOUND", error.message);
      return;
    }
    if (error instanceof NoApprovalEventError) {
      sendError(response, 409, "NO_APPROVAL_EVENT", error.message);
      return;
    }
    if (error instanceof Error && error.message === "approved_by is required") {
      sendError(response, 400, "INVALID_APPROVAL", error.message);
      return;
    }
    sendError(response, 500, "SERVER_ERROR", "Recorded-run server failed to handle the request");
  }
}

export class NoApprovalEventError extends Error {}

function recordedApproval(events: LedgerEvent[], incidentId: string): LedgerEvent {
  const event = events.find(
    (candidate) =>
      candidate.kind === "approval" &&
      candidate.payload?.incident_id === incidentId &&
      candidate.payload?.decision === "granted" &&
      candidate.payload?.scope === "plan",
  );
  if (event === undefined) throw new NoApprovalEventError(`the recording of ${incidentId} has no approval event`);
  return event;
}

function loadEvents(): LedgerEvent[] {
  return JSON.parse(readFileSync(EVENTS_FIXTURE, "utf8")) as LedgerEvent[];
}

function loadReceipt(): Receipt {
  return JSON.parse(readFileSync(RECEIPT_FIXTURE, "utf8")) as Receipt;
}

function ensureIncident(value: string | null, run: RecordedRun): void {
  if (value !== run.receipt.incident_id) throw new IncidentNotFoundError(value ?? "missing");
}

function readJson(request: IncomingMessage): Promise<unknown> {
  return new Promise((resolveBody, rejectBody) => {
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => chunks.push(chunk));
    request.on("end", () => {
      try {
        resolveBody(JSON.parse(Buffer.concat(chunks).toString("utf8")) as unknown);
      } catch {
        rejectBody(new Error("invalid JSON"));
      }
    });
    request.on("error", rejectBody);
  });
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function sendJson(response: ServerResponse, status: number, body: unknown): void {
  const payload = JSON.stringify(body);
  response.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(payload),
    "Access-Control-Allow-Origin": "*",
  });
  response.end(payload);
}

function sendError(response: ServerResponse, status: number, code: string, message: string): void {
  sendJson(response, status, { error: { code, message } });
}

function closeServer(httpServer: Server, websocketServer: WebSocketServer): Promise<void> {
  return new Promise((resolveClose, rejectClose) => {
    websocketServer.close((websocketError) => {
      if (websocketError !== undefined) {
        rejectClose(websocketError);
        return;
      }
      httpServer.close((httpError) => {
        if (httpError !== undefined) rejectClose(httpError);
        else resolveClose();
      });
    });
  });
}

class IncidentNotFoundError extends Error {
  public constructor(incidentId: string) {
    super(`Unknown incident: ${incidentId}`);
    this.name = "IncidentNotFoundError";
  }
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === resolve(fileURLToPath(import.meta.url))) {
  const replayDelay = Number(process.env.RIPPLEBACK_REPLAY_DELAY_MS ?? DEFAULT_REPLAY_DELAY_MS);
  void startRecordedRunServer(DEFAULT_PORT, createRecordedRun(), replayDelay).then(() => {
    process.stdout.write(`Recorded-run server listening on http://localhost:${DEFAULT_PORT}\n`);
  });
}
