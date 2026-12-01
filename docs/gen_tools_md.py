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
        "Executed B1 and B2 repairs on forked copies of one incident. Only the one-sided "
        "comparison exists today, as rollback_agent with mode agent_only.",
        "R2b, then R5b",
    ),
    "get_boundary_events": (
        "The real gateway's bypass events. The gateway adapter (RB_OPS_BACKEND=gateway) has code "
        "for it; that adapter has never been deployed.",
        "R2b, then R5b",
    ),
    "set_agent_config": (
        "A real gateway with agents behind it. The gateway adapter has code for it; that adapter "
        "has never been deployed.",
        "R2b, then R5b",
    ),
    "submit_task": (
        "A control-API route from the ops server to the sealed-prompt consumer and a real stack "
        "with task tokens. The eight-agent network exists (R3b) but runs only in tests.",
        "R2a, then R5b",
    ),
    "list_fault_library": (
        "A control-API route over harness/faults. The 16 simulated fault families exist in the "
        "harness; the ops server cannot reach them yet.",
        "R5b",
    ),
    "inject_fault": (
        "A control-API route over harness/faults, and a real stack to inject into.",
        "R5b",
    ),
    "upload_document": ("A control-API route to the intake on the real stack.", "R5b"),
    "send_inbound_email": ("A control-API route to the inbox agent on the real stack.", "R5b"),
    "register_tool": ("A control-API route to register a tool on the real gateway.", "R5b"),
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
        "No tool runs on the real gateway, a database, a container network, the real monitor or "
        "a model today. `get_system_health.backend` reads `simulation` and every served tool's "
        "description says so.",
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
