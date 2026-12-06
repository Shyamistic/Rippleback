"""Write docs/TOOLS.md from the ops server's own tool definitions.

    python docs/gen_tools_md.py            # rewrite docs/TOOLS.md
    python docs/gen_tools_md.py --check    # exit 1 if docs/TOOLS.md is out of date

The tool names, descriptions, argument schemas and hints come from the same `OpsServer` the public
endpoint runs (`RB_OPS_BACKEND=simulation`), so they cannot drift from `tools/list`. The "Runs on"
column is derived from the backends' capability sets. Only two things are written by hand, the
wording for tools that touch both worlds and the reason each unserved tool is missing; the
generator stops if either list no longer matches the server, and
`tests/ops/test_ops_tools_doc.py` fails when the committed file differs from this output.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import mcp_types as types

from rippleback.ops.backend import ALL_TOOLS
from rippleback.ops.config import OpsConfig
from rippleback.ops.gateway_backend import CAPABILITIES as GATEWAY_CAPABILITIES
from rippleback.ops.gateway_backend import GatewayBackend
from rippleback.ops.server import OpsServer
from rippleback.ops.sim_backend import CAPABILITIES as WORLD_CAPABILITIES
from rippleback.ops.sim_backend import SimulationBackend
from rippleback.ops.slice.backend import CAPABILITIES as SLICE_CAPABILITIES

OUTPUT: Final = Path(__file__).resolve().with_name("TOOLS.md")

SLICE: Final = "demo slice"
WORLD: Final = "simulation World"
BOTH: Final = "demo slice + simulation World"
QUEUE: Final = "ops job queue"
NOT_BUILT: Final = "not built"

#: Served tools that do not fall under one world. Written by hand because the capability sets say
#: only that a backend serves a tool, not which world answers it.
RUNS_ON_BY_HAND: Final[dict[str, str]] = {
    "get_job": QUEUE,
    "get_system_health": BOTH,
    "get_damage_graph": BOTH,
    "reset_demo_data": BOTH,
}

#: Tools in the 29-tool contract that the public endpoint does not serve: what is missing, and the
#: run that closes it (names from the task folder's ORCHESTRATION.md).
MISSING: Final[dict[str, tuple[str, str]]] = {
    "compare_repair_strategies": (
        "Executed B1 and B2 repairs on forked copies of one incident. Neither world can fork its "
        "state for it: the simulation's comparison is one-sided (rollback_agent with mode "
        "agent_only), and the real stack's PostgreSQL ledger cannot be forked. Served on the real "
        "stack as a plain note that it is unbuilt.",
        "R6 (the forked scorer)",
    ),
    "list_risky_actions": (
        "The ledger's risky actions by category, with task ids to declare as roots. It reads the "
        "real gateway's ledger. Served with RB_OPS_BACKEND=gateway.",
        "R12",
    ),
    "get_boundary_events": (
        "The real gateway's bypass events. Served with RB_OPS_BACKEND=gateway.",
        "the switch to the real stack",
    ),
    "set_agent_config": (
        "A real gateway with agents behind it. Served with RB_OPS_BACKEND=gateway.",
        "the switch to the real stack",
    ),
    "submit_task": (
        "A sealed-prompt consumer behind the gateway's intake. Served with "
        "RB_OPS_BACKEND=gateway; the simulation has none.",
        "the switch to the real stack",
    ),
    "list_fault_library": (
        "The library over harness/faults. Served with RB_OPS_BACKEND=gateway.",
        "the switch to the real stack",
    ),
    "inject_fault": (
        "A real stack to inject into. Served with RB_OPS_BACKEND=gateway.",
        "the switch to the real stack",
    ),
    "upload_document": (
        "The intake on the real stack. Served with RB_OPS_BACKEND=gateway.",
        "the switch to the real stack",
    ),
    "send_inbound_email": (
        "The inbox on the real stack. Served with RB_OPS_BACKEND=gateway.",
        "the switch to the real stack",
    ),
    "register_tool": (
        "A real gateway to register the tool on. Served with RB_OPS_BACKEND=gateway.",
        "the switch to the real stack",
    ),
}

#: The control-API routes each tool needs on the real stack, and what is different there.
GATEWAY_NEEDS: Final[dict[str, tuple[str, str]]] = {
    "list_agents": ("GET /agents", "The gateway lists the eight roles from start."),
    "get_agent": ("GET /agents, GET /events", ""),
    "get_action_log": ("GET /events", "Newest first, read backwards from the ledger head."),
    "get_alerts": ("GET /alerts", "The real monitor's alert events."),
    "list_risky_actions": ("GET /risky-actions", "The ledger's risky actions by category."),
    "get_system_health": ("GET /health", "backend reads `gateway`."),
    "list_incidents": ("GET /incidents", "Needs a repair service attached to the gateway."),
    "get_incident": ("GET /incidents/{id}", "Needs a repair service attached to the gateway."),
    "get_damage_graph": (
        "GET /incidents/{id}/graph",
        "Needs an incident_id (from quarantine_agent, an alert or rollback_agent).",
    ),
    "get_receipt": ("GET /incidents/{id}/receipt", "Needs a repair service attached."),
    "verify_receipt": (
        "GET /incidents/{id}/bundle",
        "Runs rb-verify on the exported bundle; needs a repair service attached.",
    ),
    "compare_repair_strategies": (
        "none",
        "Answers a plain note that it is unbuilt; the ledger cannot be forked.",
    ),
    "get_boundary_events": ("GET /events?kind=bypass_attempt", ""),
    "get_document": ("GET /documents/{id}", "Neutralised on the way out."),
    "get_task_status": ("GET /tasks/{id}", ""),
    "get_task_result": (
        "GET /tasks/{id}",
        "The answer is the orchestrator's task_end detail; needs a consumer to take the prompt.",
    ),
    "get_job": ("none", "The ops server's own job table."),
    "list_fault_library": ("GET /documents/{id} (probe)", "Reads harness/faults."),
    "quarantine_agent": ("POST /agents/{id}/quarantine", "Returns the incident_id of its fence."),
    "release_agent": ("POST /agents/{id}/release", "Refused while an open fence covers it."),
    "rollback_agent": ("POST /agents/{id}/rollback", "Needs a repair service attached."),
    "approve_repair": ("POST /incidents/{id}/approve", "Needs a repair service attached."),
    "execute_repair": ("POST /incidents/{id}/execute", "Needs a repair service attached."),
    "submit_task": ("POST /sealed-tasks", "Needs a consumer to take the prompt."),
    "reset_demo_data": (
        "POST /reset",
        "Restores the baseline snapshot and restarts the gateway process; the ledger is kept.",
    ),
    "upload_document": ("POST /documents", "Replaces the document the inbox reads next."),
    "send_inbound_email": ("POST /documents", "As upload_document; no mail is sent."),
    "set_agent_config": ("POST /agents/{id}/config", ""),
    "register_tool": ("POST /sandbox-tools", "A sandbox tool that only answers."),
    "inject_fault": (
        "POST /documents, /sealed-tasks, /sandbox-tools",
        "F01, F02, F03 and F05 have a surface here; the other families answer unsupported.",
    ),
}

#: Arguments every tool takes. They are described once, not in each table.
COMMON_ARGUMENTS: Final = ("session_id", "idempotency_key")


def build_server() -> OpsServer:
    config = OpsConfig(backend="simulation")
    return OpsServer(config, SimulationBackend(config))


def runs_on(name: str) -> str:
    if name in RUNS_ON_BY_HAND:
        return RUNS_ON_BY_HAND[name]
    if name in SLICE_CAPABILITIES:
        return SLICE
    if name in WORLD_CAPABILITIES:
        return WORLD
    return NOT_BUILT


def _cell(value: object) -> str:
    return " ".join(str(value).split()).replace("|", "\\|")


def _type_of(prop: Mapping[str, Any]) -> str:
    if "anyOf" in prop:
        return " or ".join(_type_of(option) for option in prop["anyOf"])
    kind = str(prop.get("type", "any"))
    if kind == "array":
        kind = f"array of {_type_of(prop.get('items', {}))}"
    if "enum" in prop:
        kind += ", one of " + ", ".join(f"`{value}`" for value in prop["enum"])
    if "minimum" in prop or "maximum" in prop:
        kind += f", {prop.get('minimum', '')} to {prop.get('maximum', '')}"
    if "default" in prop:
        default = prop["default"]
        kind += f", default `{str(default).lower() if isinstance(default, bool) else default}`"
    return kind


def _kind(tool: types.Tool) -> str:
    hints = tool.annotations
    if hints is not None and hints.read_only_hint:
        return "read-only"
    parts = ["writes"]
    if hints is not None and hints.destructive_hint:
        parts.append("destructive")
    if hints is not None and hints.idempotent_hint:
        parts.append("idempotent")
    return ", ".join(parts)


def _answers_sentence(latency: str) -> str:
    return "Returns a job id; poll `get_job`." if latency == "async" else "Answers at once."


def _common_arguments_note(tools: Mapping[str, types.Tool], served: list[str]) -> str:
    """Say which tools take `session_id` and `idempotency_key`, read from the schemas."""

    def takes(argument: str) -> list[str]:
        return [n for n in served if argument in tools[n].input_schema.get("properties", {})]

    writers = [n for n in served if _kind(tools[n]).startswith("writes")]
    if takes("idempotency_key") != writers:
        raise SystemExit("idempotency_key and the write tools no longer match; fix the wording")
    without = [n for n in served if n not in takes("session_id")]
    except_text = " except " + ", ".join(f"`{n}`" for n in without) if without else ""
    return (
        f"Every tool{except_text} also takes `session_id` (leave it out: per-judge sessions are "
        "off and everyone shares one demo world). Every tool that writes also takes an optional "
        "`idempotency_key` (repeating a call with the same key returns the first result)."
    )


def _gateway_server() -> OpsServer:
    config = OpsConfig(backend="gateway")
    backend = GatewayBackend(config)
    backend._capabilities = GATEWAY_CAPABILITIES  # what it serves when every route answers
    return OpsServer(config, backend)


def _real_stack_section(simulation_served: list[str]) -> list[str]:
    """The tools of `RB_OPS_BACKEND=gateway`, read from a server built over that backend."""
    server = _gateway_server()
    names = [name for name in ALL_TOOLS if name in server.specs]
    if sorted(names) != sorted(GATEWAY_NEEDS) or len(names) != len(ALL_TOOLS):
        raise SystemExit(
            f"GATEWAY_NEEDS must name exactly the {len(names)} tools the gateway backend serves: "
            f"{sorted(set(names) ^ set(GATEWAY_NEEDS))}"
        )
    lines = [
        "",
        "## The real stack (`RB_OPS_BACKEND=gateway`)",
        "",
        f"With `RB_OPS_BACKEND=gateway` the server serves all {len(names)} tools through the "
        "gateway's control API (`rippleback/gateway/CONTROL_API.md`). It asks the API at start "
        "and every ten seconds which routes answer and lists only those tools, so a tool whose "
        "route is missing is absent, not broken. `get_system_health.backend` reads `gateway`, "
        "and each description ends with the sentence that it runs on the real stack and that "
        "the bank and the mail behind it are mocks. The public endpoint does not run this "
        "backend yet.",
        "",
        "| Tool on the real stack | Control API route | What is different there |",
        "|---|---|---|",
    ]
    for name in names:
        route, note = GATEWAY_NEEDS[name]
        lines.append(f"| {name} | {_cell(route)} | {_cell(note)} |")
    lines.append("")
    lines.append(
        f"The simulation endpoint serves {len(simulation_served)} of these; "
        "`docs/LIMITS.md` says what has run on the real stack and what has not."
    )
    return lines


def render(server: OpsServer | None = None) -> str:
    server = server or build_server()
    tools = {tool.name: tool for tool in server.tools()}
    served = [name for name in ALL_TOOLS if name in tools]
    unserved = [name for name in ALL_TOOLS if name not in tools]

    wrong = sorted(set(RUNS_ON_BY_HAND) - set(served))
    if wrong:
        raise SystemExit(f"RUNS_ON_BY_HAND names tools the server does not serve: {wrong}")
    if set(MISSING) != set(unserved):
        raise SystemExit(
            "MISSING must list exactly the contract tools the server does not serve.\n"
            f"  unserved but not in MISSING: {sorted(set(unserved) - set(MISSING))}\n"
            f"  in MISSING but now served:   {sorted(set(MISSING) - set(unserved))}"
        )
    for name in served:
        if runs_on(name) == NOT_BUILT:
            raise SystemExit(f"{name} is served but no capability set claims it")

    lines = [
        "# Tool catalogue",
        "",
        "<!-- Generated by docs/gen_tools_md.py. Do not edit by hand: "
        "tests/ops/test_ops_tools_doc.py fails when this file and the server disagree. -->",
        "",
        f"The Rippleback ops MCP server defines {len(ALL_TOOLS)} tools "
        "(`contracts/ops_mcp.md`, `rippleback/ops/catalog.py`). The public endpoint "
        "`https://rippleback-35-154-156-136.sslip.io/mcp` runs it with `RB_OPS_BACKEND=simulation` "
        f"and lists **{len(served)}** of them. The other {len(unserved)} are not served, so no "
        "assistant sees them. This file is written by `python docs/gen_tools_md.py`; the names, "
        "descriptions, arguments and hints below are read from the running server's own tool "
        "definitions.",
        "",
        '## What "runs on" means',
        "",
        f"- **{SLICE}**: four scripted agents (matcher, approver, payments, reconciler-reporter) "
        "behind an in-process stand-in for the gateway, with a stand-in document scanner. "
        "A simulation.",
        f"- **{WORLD}**: the repair scenario. The real closure, fence, repair and receipt code on "
        "a simulated world (the real `GatewayCore`, an in-memory store, an outbox and a mock "
        "bank) with the agents vendor-master, payments and reconciler-reporter. Nothing is "
        "persisted to a database. A simulation.",
        f"- **{QUEUE}**: the server's own job table; no world sits behind it.",
        f"- **{NOT_BUILT}**: defined in the contract, not served by the public endpoint.",
        "",
        "No tool on the public endpoint runs on the real gateway, a database, a container "
        "network, the real monitor or a model. There `get_system_health.backend` reads "
        "`simulation` and every served tool's description says so. The same server runs on the "
        "real stack with `RB_OPS_BACKEND=gateway`; the section after the tables says which "
        "control-API route each tool needs there, and on that backend `get_system_health.backend` "
        'reads `gateway` and every description ends "Real stack".',
        "",
        "## Served tools",
        "",
        "| # | Tool | Kind | Answers | Runs on |",
        "|---|---|---|---|---|",
    ]
    for number, name in enumerate(served, start=1):
        spec = server.specs[name]
        answers = "job id, then `get_job`" if spec.latency == "async" else "at once"
        lines.append(
            f"| {number} | `{name}` | {_kind(tools[name])} | {answers} | {runs_on(name)} |"
        )

    lines += [
        "",
        "## Not served",
        "",
        "| Tool | What is missing | Run that closes it |",
        "|---|---|---|",
    ]
    for name in unserved:
        needs, run = MISSING[name]
        lines.append(f"| `{name}` | {_cell(needs)} | {run} |")

    lines += _real_stack_section(served)
    lines += [
        "",
        "Run names are the ones in the task folder's `ORCHESTRATION.md`; `docs/LIMITS.md` "
        "says where each run stands.",
        "",
        "## Reference",
        "",
        f"{_common_arguments_note(tools, served)} They are left out of the tables below.",
    ]
    for name in served:
        tool = tools[name]
        properties: Mapping[str, Mapping[str, Any]] = tool.input_schema.get("properties", {})
        required = set(tool.input_schema.get("required", []))
        lines += [
            "",
            f"### `{name}`",
            "",
            f"Runs on: {runs_on(name)}. {_kind(tool).capitalize()}. "
            f"{_answers_sentence(server.specs[name].latency)}",
            "",
            f"> {_cell(tool.description)}",
            "",
        ]
        shown = [arg for arg in properties if arg not in COMMON_ARGUMENTS]
        if not shown:
            lines.append("No arguments.")
            continue
        lines += ["| Argument | Type | Required | Description |", "|---|---|---|---|"]
        for arg in shown:
            prop = properties[arg]
            lines.append(
                f"| `{arg}` | {_cell(_type_of(prop))} | {'yes' if arg in required else 'no'} | "
                f"{_cell(prop.get('description', ''))} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--check", action="store_true", help="fail if docs/TOOLS.md is stale")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current.replace("\r\n", "\n") != text:
            print("docs/TOOLS.md is out of date; run: python docs/gen_tools_md.py", file=sys.stderr)
            return 1
        return 0
    with OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print(f"wrote {OUTPUT} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
