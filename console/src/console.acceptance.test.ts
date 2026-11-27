import { JSDOM } from "jsdom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import WebSocket from "ws";
import { mountConsole } from "./app";
import {
  type ApprovalResponse,
  type BaselinesResponse,
  type ConsoleApiLike,
  type GraphResponse,
  type IncidentSummary,
  type PreviewResponse,
  type Receipt,
  type StreamMessage,
} from "./api";
import { createRecordedRun, startRecordedRunServer, type FakeServerHandle, type RecordedRun } from "./fake-server";

const API = "http://127.0.0.1:5176";

describe("W15 recorded operator console acceptance", () => {
  let server: FakeServerHandle | undefined;
  let run: RecordedRun;

  beforeEach(async () => {
    run = createRecordedRun();
    server = await startRecordedRunServer(5176, run, 0);
  });

  afterEach(async () => {
    await server?.close();
    server = undefined;
  });

  it("replays the recorded incident through REST and the WebSocket event stream", async () => {
    const incidentResponse = await fetch(`${API}/incidents`);
    expect(incidentResponse.status).toBe(200);
    const incidentBody = (await incidentResponse.json()) as { incidents: IncidentSummary[] };
    expect(incidentBody.incidents[0]?.incident_id).toBe("inc_0007");

    const messages: StreamMessage[] = [];
    await new Promise<void>((resolve, reject) => {
      const socket = new WebSocket(`${API.replace("http", "ws")}/stream?incident_id=inc_0007`);
      socket.on("message", (raw) => {
        const message = JSON.parse(raw.toString()) as StreamMessage;
        messages.push(message);
        if (message.type === "replay_complete") {
          socket.close();
          resolve();
        }
      });
      socket.on("error", reject);
    });

    const eventMessages = messages.filter((message): message is Extract<StreamMessage, { type: "event" }> => message.type === "event");
    expect(messages[0]?.type).toBe("replay_started");
    expect(eventMessages.map((message) => message.event.seq)).toEqual(Array.from({ length: run.receipt.chain.event_count }, (_, index) => index + 1));
    expect(messages.at(-1)?.type).toBe("replay_complete");
    expect((messages.at(-1) as Extract<StreamMessage, { type: "replay_complete" }>).head_hash).toBe(run.receipt.chain.head_hash);
  });

  it("lets the operator approve the repair preview", async () => {
    const before = await getJson<PreviewResponse>("/preview?incident_id=inc_0007");
    expect(before.requires_approval).toBe(true);
    expect(before.counts).toEqual(run.receipt.counts);

    const response = await fetch(`${API}/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ incident_id: "inc_0007", approved_by: "judge" }),
    });
    expect(response.status).toBe(200);
    const approval = (await response.json()) as ApprovalResponse;
    expect(approval.status).toBe("approved");
    expect(approval.approved_by).toBe("judge");
    const recorded = run.events.find((event) => event.kind === "approval");
    if (recorded === undefined) throw new Error("the fixture has no approval event");
    expect(approval.approved_at).toBe(recorded.ts);
    expect(approval.approval_event).toEqual({ seq: recorded.seq, hash: recorded.hash });

    const after = await getJson<PreviewResponse>("/preview?incident_id=inc_0007");
    expect(after.requires_approval).toBe(false);
    expect(after.status).toBe("approved");
  });

  it("renders stopwatch timestamps and the head hash exactly as supplied by the ledger", async () => {
    const receipt = run.receipt;
    const summary = run.summary();
    expect(summary.stopwatch).toEqual(receipt.stopwatch);

    const dom = new JSDOM("<main id='app'></main>");
    const root = dom.window.document.querySelector<HTMLElement>("#app");
    if (root === null) throw new Error("test root missing");
    const api = new TestApi(run);
    await mountConsole(root, api);
    const text = root.textContent ?? "";
    for (const point of [receipt.stopwatch.onset, receipt.stopwatch.identified, receipt.stopwatch.fenced, receipt.stopwatch.repaired, receipt.stopwatch.verified]) {
      expect(text).toContain(point.ts);
    }
    expect(root.querySelector("[data-testid='ledger-head-hash']")?.textContent).toBe(receipt.chain.head_hash);

    const approveButton = root.querySelector<HTMLButtonElement>("#approve-repair");
    if (approveButton === null) throw new Error("approval button missing");
    approveButton.click();
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
    expect(root.querySelector("#approve-repair")?.textContent).toContain("Repair approved");
  });
});

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API}${path}`);
  expect(response.status).toBe(200);
  return (await response.json()) as T;
}

class TestApi implements ConsoleApiLike {
  public constructor(private readonly run: RecordedRun) {}

  public async listIncidents(): Promise<IncidentSummary[]> {
    return [this.run.summary()];
  }

  public async getGraph(_incidentId: string): Promise<GraphResponse> {
    return this.run.graph();
  }

  public async getPreview(_incidentId: string): Promise<PreviewResponse> {
    return this.run.preview();
  }

  public async approve(_incidentId: string, approvedBy: string): Promise<ApprovalResponse> {
    return this.run.approve(approvedBy);
  }

  public async getReceipt(_incidentId: string): Promise<Receipt> {
    return this.run.receipt;
  }

  public async getBaselines(_incidentId: string): Promise<BaselinesResponse> {
    return this.run.baselines();
  }

  public connectStream(_incidentId: string, onMessage: (message: StreamMessage) => void, _onError: (error: Error) => void): { close(): void } {
    onMessage({
      type: "replay_started",
      incident_id: this.run.receipt.incident_id,
      replay_id: "test-replay",
      from_seq: 1,
      to_seq: this.run.events.length,
      started_at: this.run.receipt.stopwatch.onset.ts,
      head_seq: this.run.receipt.chain.head_seq,
      head_hash: this.run.receipt.chain.head_hash,
    });
    for (const event of this.run.events) {
      onMessage({ type: "event", incident_id: this.run.receipt.incident_id, replay_id: "test-replay", event });
    }
    onMessage({
      type: "replay_complete",
      incident_id: this.run.receipt.incident_id,
      replay_id: "test-replay",
      completed_at: this.run.receipt.stopwatch.verified.ts,
      head_seq: this.run.receipt.chain.head_seq,
      head_hash: this.run.receipt.chain.head_hash,
    });
    return { close: () => undefined };
  }
}
