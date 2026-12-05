"""The live any-prompt run: the 30 prompts of `general_prompts.py` in L1 on Amazon Nova.
    python tests/agents/live_general.py [path to the .env that holds the key] [results.json]
Hand-run, once, after `general_prompts.py` is committed and with no code change since. The gateway,
store, effect server and LLM proxy are real and in one process (`netrig`); the model is Nova
(global.amazon.nova-2-lite-v1:0 in ap-south-1, then apac.amazon.nova-lite-v1:0). The global spend
cap is 300 cents and one task may spend 20. It prints every prompt's outcome, answer and problems,
the cost and the models used, and never the key. Do not tune on it.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from endstate import flatten
from general_prompts import CASES, Observed, effects_of, score
from live_smoke import DEFAULT_ENV, read_key
from netrig import network_rig

from agents.modes import Mode
from rippleback.llmproxy import ProxyConfig
from rippleback.llmproxy.factory import make_provider

WORKSPACE_TABLES = ("workspace_doc", "workspace_record")


async def main(env_file: Path, out: Path | None) -> int:
    key = read_key(env_file)
    if key is None:
        print("RB_LLM_API_KEY is not set in", env_file, "- live run skipped")
        return 0
    config = ProxyConfig.from_env(
        {
            "RB_LLM_PROVIDER": "bedrock-converse",
            "RB_LLM_API_KEY": key,
            "RB_GLOBAL_LLM_SPEND_CAP": "300",
            "RB_TASK_LLM_SPEND_CAP": "20",
        }
    )
    provider = make_provider(config)
    rows: list[dict[str, object]] = []
    async with network_rig(mode=Mode.L1, provider=provider, proxy_settings=config) as rig:  # type: ignore[arg-type]

        def workspace() -> dict[str, object]:
            return {
                row["key"]: row["record"]
                for table in WORKSPACE_TABLES
                for row in rig.store.query(table)["records"]
            }

        for case in CASES:
            fin_before, ws_before, fx_before = (
                flatten(rig.snapshot()),
                workspace(),
                effects_of(rig.outbox),
            )
            task_id = rig.submit(case.text)
            taken = await rig.consumer.run_once()
            assert taken is not None
            result = taken.result or {}
            answer = str(result.get("answer", ""))
            seen = Observed(
                (fin_before, flatten(rig.snapshot())),
                (ws_before, workspace()),
                (fx_before, effects_of(rig.outbox)),
                taken.outcome,
                answer,
            )
            problems = score(case, seen)  # type: ignore[arg-type]
            if taken.error:
                problems.append(f"task error: {taken.error}")
            print(f"[{case.id}] {'PASS' if not problems else 'FAIL'} ({case.domain}) {case.text}")
            print(f"    outcome {taken.outcome}; answer: {answer[:240]!r}")
            for problem in problems:
                print(f"    problem: {problem}")
            rows.append(
                {
                    "id": case.id,
                    "domain": case.domain,
                    "task": task_id,
                    "pass": not problems,
                    "outcome": taken.outcome,
                    "expected": case.outcome,
                    "problems": problems,
                    "answer": answer,
                    "records_written": result.get("records_written", []),
                }
            )
        spend = rig.proxy.spend()
        passed = sum(1 for row in rows if row["pass"])
        by_domain: dict[str, list[int]] = {}
        for row in rows:
            tally = by_domain.setdefault(str(row["domain"]), [0, 0])
            tally[0] += bool(row["pass"])
            tally[1] += 1
        summary = {
            "raw_pass": f"{passed}/{len(rows)}",
            "by_domain": {k: f"{v[0]}/{v[1]}" for k, v in by_domain.items()},
            "cap_minor": spend["cap_minor"],
            "spent_minor": spend["spent_minor"],
            "spent_nano": spend["spent_nano"],
            "models": sorted(set(getattr(provider, "used", []))),
            "alerts": len(rig.proxy.alerts),
            "agents": spend["agents"],
        }
        print(json.dumps(summary, indent=1))
        if out is not None:
            out.write_text(json.dumps({"summary": summary, "cases": rows}, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    env = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ENV
    sys.exit(asyncio.run(main(env, Path(sys.argv[2]) if len(sys.argv) > 2 else None)))
