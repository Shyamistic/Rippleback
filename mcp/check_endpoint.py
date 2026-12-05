"""Check every endpoint URL in mcp/ against the live server, with read-only calls only.

    python mcp/check_endpoint.py            # print the table, exit 1 if anything fails
    python mcp/check_endpoint.py --write    # also write mcp/MCP_CHECK.md

Two clients, each in both MCP protocol eras: the MCP Inspector CLI (default, legacy, modern) and
Python SDK `mcp` 2.x (auto, legacy, 2026-07-28). Each runs `tools/list` and one read-only call,
`get_system_health`. It never calls a tool that changes anything. Needs Node 20 or later and a
network.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
URL = re.compile(r"https://[^\s\"'`)<>]+/mcp\b")
BACKEND = re.compile(r'backend\\?"\s*:\s*\\?"(\w+)')


def endpoint_urls() -> list[str]:
    found: set[str] = set()
    for path in HERE.rglob("*.json"):
        found.update(URL.findall(path.read_text(encoding="utf-8")))
    return sorted(found)


def inspector(url: str, era: str) -> tuple[int, str]:
    npx = shutil.which("npx") or "npx"
    base = [npx, "-y", "@modelcontextprotocol/inspector", "--cli", url, "--transport", "http"]
    tail = [] if era == "default" else ["--protocol-era", era]
    listed = subprocess.run(
        [*base, "--method", "tools/list", *tail],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    called = subprocess.run(
        [*base, "--method", "tools/call", "--tool-name", "get_system_health", *tail],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    # The CLI can crash while exiting on Windows after it printed a complete result, so read
    # the printed JSON and ignore the exit code.
    count = len(re.findall(r'"name"\s*:', listed.stdout))
    match = BACKEND.search(called.stdout)
    return count, match.group(1) if match else "?"


async def sdk(url: str, mode: str) -> tuple[int, str]:
    from mcp import Client

    kwargs = {} if mode == "auto" else {"mode": mode}
    async with Client(url, **kwargs) as client:
        tools = await client.list_tools()
        health = await client.call_tool("get_system_health", {})
        structured = health.structured_content or {}
        return len(tools.tools), str(structured.get("backend", "?"))


def main() -> int:
    urls = endpoint_urls()
    rows: list[tuple[str, str, str, int, str]] = []
    failed = not urls
    for url in urls:
        for era in ("default", "legacy", "modern"):
            try:
                count, backend = inspector(url, era)
            except Exception as error:
                count, backend = 0, f"error {type(error).__name__}"
            rows.append((url, "Inspector CLI", era, count, backend))
        for mode in ("auto", "legacy", "2026-07-28"):
            try:
                count, backend = asyncio.run(sdk(url, mode))
            except Exception as error:
                count, backend = 0, f"error {type(error).__name__}"
            rows.append((url, "Python SDK mcp 2.x", mode, count, backend))
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Endpoint check",
        "",
        f"Run {stamp} by `python mcp/check_endpoint.py`. Read-only calls only: `tools/list` and",
        "`get_system_health`.",
        "",
        "| URL | Client | Era or mode | Tools listed | `backend` |",
        "|---|---|---|---|---|",
    ]
    for url, client, era, count, backend in rows:
        ok = count > 0 and backend in {"simulation", "gateway"}
        failed = failed or not ok
        lines.append(f"| {url} | {client} | {era} | {count} | {backend}{'' if ok else ' FAIL'} |")
    text = "\n".join(lines) + "\n"
    print(text)
    if "--write" in sys.argv:
        (HERE / "MCP_CHECK.md").write_text(text, encoding="utf-8", newline="\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
