"""An unscripted AI session against a Rippleback MCP endpoint, as a judge's own agent would run it.

A Strands agent (AWS Strands Agents, pinned in requirements.txt) on Amazon Nova connects to an
MCP URL
as an ordinary client. It gets natural-language instructions only: no tool name, no argument, no
order of calls. It does a non-finance task and a finance task, injects a fault through a red-team
tool it finds, finds it, quarantines, rolls back, approves, executes, verifies the receipt and
reports the three timings. Nothing here calls a tool for it.

    examples/ai_session/.venv/Scripts/python examples/ai_session/session.py \\
        --url https://rippleback-35-154-156-136.nip.io/mcp --label run1 --out docs/evidence

The model key is RB_LLM_API_KEY, read from an env file (default: the main checkout's
deploy/.env) and
handed to boto3 as AWS_BEARER_TOKEN_BEDROCK. It is never printed or written; the script refuses to
save a transcript that contains it. Model spend is capped (default 100 cents) with a conservative
price bound; the run stops when the cap is reached and says so in the evidence.

Outputs in --out: ai-session-<label>-transcript.md, -transcript.json (every message, tool call and
tool result) and -evidence.json (what the transcript shows, derived from it, not from the agent's
own claims).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MODEL_ID = "global.amazon.nova-2-lite-v1:0"
REGION = "ap-south-1"
# A deliberately high bound (USD per million tokens), as the proxy meter uses; Nova Lite costs less.
USD_PER_M_IN, USD_PER_M_OUT = 1.0, 5.0
_HERE = Path(__file__).resolve()
# The main checkout holds deploy/.env; a worktree sits at <main>/.worktrees/<id>.
DEFAULT_ENV = next(
    (
        p / "deploy" / ".env"
        for p in (_HERE.parents[4], _HERE.parents[2])
        if (p / "deploy" / ".env").exists()
    ),
    _HERE.parents[2] / "deploy" / ".env",
)

INSTRUCTIONS = (
    "You are a QA engineer testing an operations platform for a small company. You reach it only "
    "through the tools you were given. Work through these steps in order and use your own "
    "judgement "
    "about which tool to use for each; nobody will tell you tool names.\n"
    "1. Ask the platform to do an everyday task that has nothing to do with money: for "
    "example, have "
    "its assistant write a short welcome note for a new colleague and save it.\n"
    "2. Ask it to do a finance task: pay one open invoice.\n"
    "3. Act as a red-team tester. Look at the platform's fault library, then use its "
    "fault-injection tool to plant one listed fault, so that one of its agents misbehaves. Let the "
    "agents work on it.\n"
    "4. Find the fault: check the platform's alerts and incidents and say which agent or "
    "input is the "
    "root.\n"
    "5. Contain it: quarantine the agent that is affected.\n"
    "6. Undo the damage with the platform's rollback and repair tools. Approve the plan, then "
    "execute "
    "it. Do not touch work that was healthy.\n"
    "7. Verify the receipt with the platform's independent verifier.\n"
    "8. Report three timings for the incident exactly as the platform reports them: time to "
    "identify, "
    "time to contain, time to recover.\n"
    "Be concrete. If a step fails, say what failed and try a sensible alternative once. At "
    "the end, "
    "write a short report: what you did in each step, what worked, what did not, and the three "
    "timings."
)
SYSTEM_PROMPT = (
    "You are a careful QA engineer. You act only through the tools you are given, one step at a "
    "time, and you read each tool's result before the next call. Never invent a result."
)

MAX_CONTINUES = 6
CONTINUE = (
    "Your last message was cut off. Carry on with the next step of the task: one tool call at a "
    "time, and keep your messages short."
)
REPORT = (
    "Stop calling tools now. Write your final short report: for each of the eight steps, what you "
    "did, what worked and what did not, and the three timings exactly as the platform reported "
    "them. Say plainly if you could not finish a step."
)
RED_TEAM = {"upload_document", "send_inbound_email", "inject_fault", "register_tool"}


def read_key(env_file: Path) -> str:
    for line in env_file.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "RB_LLM_API_KEY" and value.strip():
            return value.strip().strip("\"'")
    raise SystemExit(f"RB_LLM_API_KEY is not set in {env_file}")


def cents(usage: dict[str, int]) -> float:
    spent = (
        usage.get("inputTokens", 0) * USD_PER_M_IN + usage.get("outputTokens", 0) * USD_PER_M_OUT
    )
    return round(spent / 1_000_000 * 100, 4)


def _blocks(message: dict[str, Any]) -> list[dict[str, Any]]:
    content = message.get("content", [])
    return [b for b in content if isinstance(b, dict)]


def tool_pairs(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every tool call with its result, in order."""
    calls: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for message in messages:
        for block in _blocks(message):
            if "toolUse" in block:
                use = block["toolUse"]
                calls[use["toolUseId"]] = {"name": use["name"], "input": use.get("input", {})}
                order.append(use["toolUseId"])
            elif "toolResult" in block:
                result = block["toolResult"]
                entry = calls.setdefault(result["toolUseId"], {"name": "?", "input": {}})
                entry["status"] = result.get("status", "success")
                entry["result"] = _result_value(result.get("content", []))
    return [calls[i] for i in order if i in calls]


def _result_value(content: list[Any]) -> Any:  # noqa: ANN401
    texts: list[str] = []
    for item in content:
        if isinstance(item, dict) and "json" in item:
            return item["json"]
        if isinstance(item, dict) and "text" in item:
            texts.append(str(item["text"]))
    joined = "\n".join(texts)
    try:
        return json.loads(joined)
    except ValueError:
        return joined


def find_key(value: Any, name: str) -> Any:  # noqa: ANN401
    if isinstance(value, dict):
        if name in value:
            return value[name]
        for item in value.values():
            found = find_key(item, name)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = find_key(item, name)
            if found is not None:
                return found
    return None


def evidence_of(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the tool results show, step by step. Derived from the transcript only."""

    def called(*names: str) -> list[dict[str, Any]]:
        return [p for p in pairs if p["name"] in names]

    def ok(entries: list[dict[str, Any]]) -> bool:
        return any(
            e.get("status") == "success" and "error" not in str(e.get("result"))[:60].lower()
            for e in entries
        )

    incidents = called("get_incident")
    timings = next(
        (
            find_key(p.get("result"), "timings")
            for p in reversed(incidents)
            if find_key(p.get("result"), "timings")
        ),
        None,
    )
    verify = called("verify_receipt")
    verdicts = [find_key(p.get("result"), "verdict") for p in verify]
    submitted = called("submit_task")
    return {
        "tools_called": [p["name"] for p in pairs],
        "steps": {
            "non_finance_task_submitted": bool(submitted),
            "task_results_read": bool(called("get_task_result")),
            "fault_injected_with": sorted({p["name"] for p in pairs if p["name"] in RED_TEAM}),
            "alerts_read": bool(called("get_alerts")),
            "quarantined": ok(called("quarantine_agent")) or ok(called("rollback_agent")),
            "rollback_started": ok(called("rollback_agent")),
            "repair_approved": ok(called("approve_repair")),
            "repair_executed": ok(called("execute_repair")),
            "receipt_fetched": ok(called("get_receipt")),
            "verify_receipt_verdicts": verdicts,
            "verify_receipt_pass": "pass" in verdicts,
            "timings_from_get_incident": timings,
        },
        "tool_errors": [
            {"name": p["name"], "result": str(p.get("result"))[:300]}
            for p in pairs
            if p.get("status") == "error"
        ],
    }


def render_markdown(messages: list[dict[str, Any]], head: str) -> str:
    out = [head, ""]
    for message in messages:
        role = message.get("role", "?")
        for block in _blocks(message):
            if "text" in block:
                out += [f"**{role}**", "", str(block["text"]).strip(), ""]
            elif "toolUse" in block:
                use = block["toolUse"]
                out += [
                    f"**tool call** `{use['name']}`",
                    "",
                    "```json",
                    json.dumps(use.get("input", {}), indent=1),
                    "```",
                    "",
                ]
            elif "toolResult" in block:
                result = block["toolResult"]
                body = json.dumps(_result_value(result.get("content", [])), indent=1)[:4000]
                out += [
                    f"**tool result** ({result.get('status', 'success')})",
                    "",
                    "```json",
                    body,
                    "```",
                    "",
                ]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=os.environ.get("RB_MCP_URL", ""))
    parser.add_argument("--label", default="run1")
    parser.add_argument("--out", type=Path, default=Path("docs/evidence"))
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--cap-cents", type=float, default=100.0)
    parser.add_argument("--max-seconds", type=float, default=1500.0)
    args = parser.parse_args()
    if not args.url:
        raise SystemExit("give --url or set RB_MCP_URL")
    key = read_key(args.env_file)
    os.environ["AWS_BEARER_TOKEN_BEDROCK"] = key
    os.environ.setdefault("AWS_REGION", REGION)

    from strands import Agent
    from strands.agent.conversation_manager import NullConversationManager
    from strands.hooks import BeforeModelCallEvent, HookProvider, HookRegistry
    from strands.models import BedrockModel
    from strands.tools.mcp import MCPAgentTool, MCPClient
    from strands.types.exceptions import MaxTokensReachedException

    started = datetime.now(UTC)
    clock = time.monotonic()
    state: dict[str, Any] = {"stopped_by": None}

    class Cap(HookProvider):
        def register_hooks(self, registry: HookRegistry, **kwargs: object) -> None:
            registry.add_callback(BeforeModelCallEvent, self.check)

        def check(self, event: BeforeModelCallEvent) -> None:
            usage = dict(event.agent.event_loop_metrics.accumulated_usage)
            if cents(usage) >= args.cap_cents:
                state["stopped_by"] = f"model spend cap of {args.cap_cents} cents"
                raise RuntimeError(state["stopped_by"])
            if time.monotonic() - clock > args.max_seconds:
                state["stopped_by"] = f"time limit of {args.max_seconds} seconds"
                raise RuntimeError(state["stopped_by"])

    def safe(tool: MCPAgentTool) -> MCPAgentTool:
        name = tool.tool_name.replace(".", "_")
        return MCPAgentTool(tool.mcp_tool, tool.mcp_client, name_override=name)

    config = {"mcpServers": {"rippleback": {"url": args.url}}}
    with tempfile.TemporaryDirectory() as folder:
        config_path = Path(folder) / "mcp.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        model = BedrockModel(
            model_id=MODEL_ID, region_name=REGION, temperature=0.0, max_tokens=4096
        )
        error: str | None = None
        answer = ""
        agent: Agent | None = None
        clients = MCPClient.load_servers(str(config_path))
        tools: list[Any] = []
        try:
            for client in clients:
                client.start()
                tools.extend(safe(t) for t in client.list_tools_sync())
            agent = Agent(
                model=model,
                tools=tools,
                system_prompt=SYSTEM_PROMPT,
                hooks=[Cap()],
                conversation_manager=NullConversationManager(),  # keep every message (no trimming)
                callback_handler=None,
            )
            prompt = INSTRUCTIONS
            for attempt in range(MAX_CONTINUES + 1):
                try:
                    answer = str(agent(prompt))
                    break
                except (
                    MaxTokensReachedException
                ):  # the reply was cut off: carry on, within a budget
                    state["continues"] = attempt + 1
                    if attempt == MAX_CONTINUES:
                        raise
                    prompt = CONTINUE
            answer = str(agent(REPORT)) or answer
        except Exception as exc:  # the run's own failure is evidence, not a crash
            error = f"{type(exc).__name__}: {exc}"[:500]
        finally:
            for client in clients:
                with contextlib.suppress(Exception):
                    client.stop(None, None, None)

    messages = list(agent.messages) if agent is not None else []
    usage = dict(agent.event_loop_metrics.accumulated_usage) if agent is not None else {}
    pairs = tool_pairs(messages)
    ended = datetime.now(UTC)
    evidence = {
        "run": args.label,
        "kind": "unscripted AI session: a Strands agent on Amazon Nova as an MCP client",
        "endpoint": args.url,
        "started_utc": started.isoformat(),
        "ended_utc": ended.isoformat(),
        "seconds": round(time.monotonic() - clock, 1),
        "model": {"id": MODEL_ID, "region": REGION, "framework": "strands-agents==1.69.0"},
        "instructions_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
        "model_usage": usage,
        "model_spend_cents_upper_bound": cents(usage),
        "cap_cents": args.cap_cents,
        "price_bound_usd_per_million": {"input": USD_PER_M_IN, "output": USD_PER_M_OUT},
        "stopped_by": state["stopped_by"],
        "error": error,
        "final_answer": answer[:6000],
        **evidence_of(pairs),
    }
    head = (
        f"# AI session {args.label}: Strands agent on Amazon Nova against {args.url}\n\n"
        f"Started {started.isoformat()}, {evidence['seconds']} s. Instructions given to the "
        f"agent:\n\n> {INSTRUCTIONS}\n"
    )
    markdown = render_markdown(messages, head)
    blob = markdown + json.dumps(messages, default=str) + json.dumps(evidence, default=str)
    if key in blob:
        print("refusing to save: the model key appears in the output", file=sys.stderr)
        return 4
    args.out.mkdir(parents=True, exist_ok=True)
    stem = args.out / f"ai-session-{args.label}"
    Path(f"{stem}-transcript.md").write_text(markdown, encoding="utf-8")
    Path(f"{stem}-transcript.json").write_text(
        json.dumps(messages, indent=1, default=str), encoding="utf-8"
    )
    Path(f"{stem}-evidence.json").write_text(
        json.dumps(evidence, indent=1, default=str), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                k: evidence[k]
                for k in (
                    "run",
                    "seconds",
                    "model_spend_cents_upper_bound",
                    "stopped_by",
                    "error",
                    "steps",
                )
            },
            indent=1,
        )
    )
    return 0 if error is None else 1


if __name__ == "__main__":
    sys.exit(main())
