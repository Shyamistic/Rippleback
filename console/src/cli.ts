import { ConsoleApi } from "./api";

const apiBase = process.env.RIPPLEBACK_CONSOLE_API ?? "http://localhost:5176";
const api = new ConsoleApi(apiBase, `${apiBase}/stream`);
const [command, incidentId = "inc_0007", ...rest] = process.argv.slice(2);

try {
  switch (command) {
    case "incidents":
      print(await api.listIncidents());
      break;
    case "graph":
      print(await api.getGraph(incidentId));
      break;
    case "preview":
      print(await api.getPreview(incidentId));
      break;
    case "approve":
      print(await api.approve(incidentId, valueAfter(rest, "--by") ?? "operator"));
      break;
    case "receipt":
      print(await api.getReceipt(incidentId));
      break;
    case "verify": {
      const receipt = await api.getReceipt(incidentId);
      process.stdout.write(`receipt ${receipt.incident_id}: ledger head seq ${receipt.chain.head_seq}\n`);
      process.stdout.write(`head hash ${receipt.chain.head_hash}\n`);
      process.stdout.write("Cryptographic verification: run rb-verify on the exported bundle.\n");
      break;
    }
    default:
      process.stderr.write("Usage: rb incidents | graph <id> | preview <id> | approve <id> [--by name] | receipt <id> | verify <id>\n");
      process.exitCode = 2;
  }
} catch (error) {
  process.stderr.write(`${error instanceof Error ? error.message : "Console command failed"}\n`);
  process.exitCode = 1;
}

function valueAfter(values: string[], flag: string): string | undefined {
  const index = values.indexOf(flag);
  return index < 0 ? undefined : values[index + 1];
}

function print(value: unknown): void {
  process.stdout.write(`${JSON.stringify(value, null, 2)}\n`);
}
