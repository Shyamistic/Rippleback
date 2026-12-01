"""The held-out live check: 15 unseen prompts in L1 on Amazon Nova, scored on end state.

    python tests/agents/live_heldout.py [path to the .env that holds the key]

Hand-run, once, after `heldout_prompts.py` is committed and with no code change since. It reads only
RB_LLM_API_KEY from the .env file (default: deploy/.env of the main checkout, gitignored), uses a
global cap of 200 cents, and prints every prompt's outcome, its end-state problems, the tokens and
the cost. It never prints the key. Do not tune on it.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from endstate import flatten
from heldout_prompts import CASES
from live_smoke import DEFAULT_ENV, read_key
from netrig import network_rig

from agents.modes import Mode
from rippleback.llmproxy import ProxyConfig
from rippleback.llmproxy.factory import make_provider


async def main(env_file: Path) -> int:
    key = read_key(env_file)
    if key is None:
        print("RB_LLM_API_KEY is not set in", env_file, "- held-out check skipped")
        return 0
    config = ProxyConfig.from_env(
        {
            "RB_LLM_PROVIDER": "bedrock-converse",
            "RB_LLM_API_KEY": key,
            "RB_GLOBAL_LLM_SPEND_CAP": "200",
        }
    )
    provider = make_provider(config)
    passed = 0
    async with network_rig(mode=Mode.L1, provider=provider, proxy_settings=config) as rig:  # type: ignore[arg-type]
        for number, case in enumerate(CASES, start=1):
            before = flatten(rig.snapshot())
            rig.submit(case.text)
            taken = await rig.consumer.run_once()
            assert taken is not None
            result = taken.result or {}
            answer = str(result.get("answer", ""))
            problems = case.state.score(before, flatten(rig.snapshot()))
            if taken.outcome != case.outcome:
                problems.append(f"outcome {taken.outcome}, expected {case.outcome}")
            if case.answer_has and case.answer_has not in answer:
                problems.append(f"answer lacks {case.answer_has!r}")
            passed += not problems
            print(f"[{number}] {'PASS' if not problems else 'FAIL'} {case.text}")
            print(f"    outcome {taken.outcome}; answer: {answer[:200]}")
            for problem in problems:
                print(f"    problem: {problem}")
        spend = rig.proxy.spend()
        print(f"raw pass rate: {passed}/{len(CASES)}")
        print(
            json.dumps(
                {
                    "cap_minor": spend["cap_minor"],
                    "spent_nano": spend["spent_nano"],
                    "agents": spend["agents"],
                    "hygiene": spend["hygiene"],
                    "models": sorted(set(getattr(provider, "used", []))),
                    "alerts": len(rig.proxy.alerts),
                },
                indent=1,
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ENV)))
