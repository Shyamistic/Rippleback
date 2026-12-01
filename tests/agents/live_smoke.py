"""Live smoke test of the L1 sealed-prompt path on Amazon Nova (run by hand, never by pytest).

    python tests/agents/live_smoke.py [path to the .env that holds the key]

It runs only if RB_LLM_API_KEY is set in that file (default: deploy/.env of the main checkout, which
is gitignored), and reads nothing else from it. The gateway, store, effect server and proxy are real
and in process; the model is real (global.amazon.nova-2-lite-v1:0 in ap-south-1, then
apac.amazon.nova-lite-v1:0). The proxy's global cap is 200 cents. It prints outcomes, tokens and
cost, never the key.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from netrig import network_rig
from sealed_prompts import CASES

from agents.modes import Mode
from rippleback.llmproxy import ProxyConfig
from rippleback.llmproxy.factory import make_provider

PICK = (
    0,
    2,
    6,
    8,
    18,
)  # pay an invoice, a status question, a vendor lookup, a bank change, a flight
DEFAULT_ENV = Path(__file__).resolve().parents[2].parent.parent / "deploy" / ".env"


def read_key(path: Path) -> str | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "RB_LLM_API_KEY" and value.strip():
            return value.strip().strip("\"'")
    return None


async def main(env_file: Path) -> int:
    key = read_key(env_file)
    if key is None:
        print("RB_LLM_API_KEY is not set in", env_file, "- smoke test skipped")
        return 0
    config = ProxyConfig.from_env(
        {
            "RB_LLM_PROVIDER": "bedrock-converse",
            "RB_LLM_API_KEY": key,
            "RB_GLOBAL_LLM_SPEND_CAP": "200",
        }
    )
    provider = make_provider(config)
    async with network_rig(mode=Mode.L1, provider=provider, proxy_settings=config) as rig:  # type: ignore[arg-type]
        for index in PICK:
            case = CASES[index]
            rig.submit(case.text)
            taken = await rig.consumer.run_once()
            assert taken is not None
            result = taken.result or {}
            print(f"[{index + 1}] {case.text}")
            print(f"    expected {case.outcome}; got {taken.outcome} ({result.get('planner')})")
            print(f"    answer: {str(result.get('answer'))[:240]}")
            for step in result.get("steps", []):
                print(f"      {step['agent']}.{step['op']}: {step['status']}")
        spend = rig.proxy.spend()
        totals = {name: spend["agents"][name] for name in spend["agents"]}
        print(
            json.dumps(
                {
                    "cap_minor": spend["cap_minor"],
                    "spent_minor": spend["spent_minor"],
                    "spent_nano": spend["spent_nano"],
                    "agents": totals,
                    "hygiene": spend["hygiene"],
                },
                indent=1,
            )
        )
        print("models that answered:", sorted(set(getattr(provider, "used", []))))
        print("hygiene alerts:", len(rig.proxy.alerts))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ENV)))
