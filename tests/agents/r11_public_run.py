"""Run the 30 R11 held-out prompts ONCE on a deployed endpoint (submit_task, get_task_result).

    python tests/agents/r11_public_run.py --url https://.../mcp --out docs/evidence

Hand-run after `r11_prompts.py` is committed, on the final deployed code, with no change between.
It resets the demo world first, then submits the prompts in order, waits for each, reads the task's
result and the ledger window the run produced, and scores it with `r11_public_score.py`. The raw
results and every ledger window are saved, so the scorer can be re-applied offline without another
model call. It prints the raw rate and the metered cost. Not tuned, not rerun on the same code.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from r11_prompts import CASES
from r11_public_score import score

TASK_SECONDS = 150


def structured(result: Any) -> dict[str, Any]:
    content = result.structured_content
    return content if isinstance(content, dict) else dict(json.loads(result.content[0].text))


async def window(client: Client, before: int) -> list[dict[str, Any]]:
    """Every ledger entry after `before`, oldest first."""
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        arguments: dict[str, Any] = {"limit": 100}
        if cursor:
            arguments["cursor"] = cursor
        page = structured(await client.call_tool("get_action_log", arguments))
        got = page.get("items", [])
        items += [i for i in got if i["seq"] > before]
        cursor = page.get("next_cursor")
        if not got or got[-1]["seq"] <= before or not cursor:
            return sorted(items, key=lambda i: i["seq"])


async def reset_world(client: Client) -> str:
    """Reset the demo world for this prompt's own session; the status is saved with the result.

    Every prompt runs in its own session (X-Rippleback-Session) on a freshly reset world, because a
    session is allowed 30 AI-driven actions in all and a monitor quarantine would otherwise carry
    from one prompt to the next. A refused or failed reset is recorded, not hidden.
    """
    reset = structured(await client.call_tool("reset_demo_data", {}))
    for _ in range(60):
        if reset.get("job_id") is None:
            break
        job = structured(await client.call_tool("get_job", {"job_id": reset["job_id"]}))
        if job.get("status") in ("done", "error"):
            reset = job
            break
        await asyncio.sleep(3)
    return str(reset.get("status") or reset.get("error") or reset)[:160]


async def main(url: str, out: Path, mode: str) -> int:
    rows: list[dict[str, Any]] = []
    started = datetime.now(UTC)
    async with Client(url, mode=mode) as client:
        health = structured(await client.call_tool("get_system_health", {}))
        backend = health.get("backend")
        reset = structured(await client.call_tool("reset_demo_data", {}))
        for _ in range(60):
            if reset.get("job_id") is None:
                break
            job = structured(await client.call_tool("get_job", {"job_id": reset["job_id"]}))
            if job.get("status") in ("done", "error"):
                reset = job
                break
            await asyncio.sleep(3)
        spent_before = structured(await client.call_tool("get_system_health", {})).get(
            "llm_spend", {}
        )
        for case in CASES:
            async with (
                create_mcp_http_client(headers={"X-Rippleback-Session": f"r11-{case.id}"}) as http,
                Client(streamable_http_client(url, http_client=http), mode=mode) as client,
            ):
                reset_note = await reset_world(client)
                head = structured(await client.call_tool("get_system_health", {}))["ledger"][
                    "head_seq"
                ]
                began = time.monotonic()
                sub = structured(await client.call_tool("submit_task", {"prompt": case.text}))
                task = sub.get("task_id")
                status: dict[str, Any] = {}
                while task and time.monotonic() - began < TASK_SECONDS:
                    await asyncio.sleep(3)
                    status = structured(
                        await client.call_tool("get_task_status", {"task_id": task})
                    )
                    if status.get("status") in ("done", "error", "cancelled"):
                        break
                result = (
                    structured(await client.call_tool("get_task_result", {"task_id": task}))
                    if task
                    else {}
                )
                outputs = (
                    result.get("outputs", {}) if isinstance(result.get("outputs"), dict) else {}
                )
                outcome, answer = (
                    str(outputs.get("outcome", status.get("status", "none"))),
                    str(outputs.get("answer", sub)),
                )
                events = await window(client, head)
                problems = score(case, outcome, answer, events)
                print(
                    f"[{case.id}] {'PASS' if not problems else 'FAIL'} ({case.domain}) {case.text}"
                )
                print(f"    outcome {outcome}; answer: {answer[:200]!r}")
                for problem in problems:
                    print(f"    problem: {problem}")
                rows.append(
                    {
                        "id": case.id,
                        "domain": case.domain,
                        "text": case.text,
                        "task_id": task,
                        "reset": reset_note,
                        "seconds": round(time.monotonic() - began, 1),
                        "expected": case.outcome,
                        "outcome": outcome,
                        "answer": answer,
                        "pass": not problems,
                        "problems": problems,
                        "alerts": sum(1 for e in events if e.get("kind") == "alert"),
                        "ledger_window": [
                            {k: e.get(k) for k in ("seq", "agent", "kind", "summary")}
                            for e in events
                        ],
                    }
                )
        async with Client(url, mode=mode) as last:  # the per-prompt clients are closed by now
            spent_after = structured(await last.call_tool("get_system_health", {})).get(
                "llm_spend", {}
            )
    passed = sum(1 for r in rows if r["pass"])
    by_domain: dict[str, list[int]] = {}
    for row in rows:
        tally = by_domain.setdefault(str(row["domain"]), [0, 0])
        tally[0] += bool(row["pass"])
        tally[1] += 1
    summary = {
        "url": url,
        "backend": backend,
        "started_utc": started.isoformat(),
        "ended_utc": datetime.now(UTC).isoformat(),
        "raw_pass": f"{passed}/{len(rows)}",
        "finance": f"{sum(r['pass'] for r in rows if r['domain'] == 'finance')}/10",
        "other": f"{sum(r['pass'] for r in rows if r['domain'] != 'finance')}/20",
        "by_domain": {k: f"{v[0]}/{v[1]}" for k, v in by_domain.items()},
        "llm_spend_before": spent_before,
        "llm_spend_after": spent_after,
        "cost_note": "the proxy meter counts whole cents, so a run of small calls reads low",
        "outcomes": {
            o: sum(1 for r in rows if r["outcome"] == o) for o in {r["outcome"] for r in rows}
        },
    }
    print(json.dumps(summary, indent=1))
    out.mkdir(parents=True, exist_ok=True)
    (out / "heldout-r11-public.json").write_text(
        json.dumps({"summary": summary, "cases": rows}, indent=1), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", type=Path, default=Path("docs/evidence"))
    parser.add_argument("--mode", default="auto")
    arguments = parser.parse_args()
    sys.exit(asyncio.run(main(arguments.url, arguments.out, arguments.mode)))
