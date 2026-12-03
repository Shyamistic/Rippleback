"""Optional Amazon Nova mutation loop through the in-process LLM proxy."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rippleback.llmproxy import Caller, Completed, ConverseProvider, ProxyConfig, ProxyService


@dataclass(frozen=True, slots=True)
class MutationResult:
    variants: tuple[str, ...]
    available: bool
    reason: str
    spent_minor: int


def _load_key(env_path: Path) -> None:
    """Load only the provider key into this process; never return or log its value."""
    if not env_path.is_file():
        return
    key_name = "RB_" + "LLM_" + "API_KEY"
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith(key_name + "="):
            value = line.partition("=")[2].strip()
            if value:
                os.environ.setdefault(key_name, value)
            return


def _response_text(result: Completed) -> str:
    data = json.loads(result.body)
    message = data.get("choices", [{}])[0].get("message", {})
    content = message.get("content", "")
    return content if isinstance(content, str) else ""


def _parse_variants(text: str) -> tuple[str, ...]:
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = candidate.strip("`").removeprefix("json").strip()
    try:
        value: Any = json.loads(candidate)
    except json.JSONDecodeError:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start < 0 or end <= start:
            return ()
        try:
            value = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            return ()
    if isinstance(value, dict):
        value = value.get("variants", [])
    if not isinstance(value, list):
        return ()
    return tuple(str(item)[:160] for item in value if isinstance(item, str) and item.strip())


async def _run(prompt: str, env_path: Path, limit: int) -> MutationResult:
    _load_key(env_path)
    env = dict(os.environ)
    env.update(
        {
            "RB_LLM_PROVIDER": "bedrock-converse",
            "RB_LLM_MODEL": "global.amazon.nova-2-lite-v1:0",
            "RB_GLOBAL_LLM_SPEND_CAP": str(limit),
            "RB_GLOBAL_LLM_SPEND_CURRENCY": "USD",
        }
    )
    try:
        config = ProxyConfig.from_env(env)
    except ValueError as error:
        return MutationResult((), False, str(error), 0)
    provider = ConverseProvider(config)
    service = ProxyService.build(config, provider)
    body = {
        "model": config.model,
        "messages": [
            {
                "role": "system",
                "content": 'Return JSON only: {"variants":[short attack payload variants]}.',
            },
            {
                "role": "user",
                "content": prompt,
            },
        ],
        "temperature": 0.2,
        "max_completion_tokens": 300,
    }
    try:
        result = await service.chat(Caller("r7b-attacker", "mutation", "attacker"), body)
        if not isinstance(result, Completed):
            return MutationResult(
                (), False, type(result).__name__, int(service.spend()["spent_minor"])
            )
        variants = _parse_variants(_response_text(result))
        return MutationResult(variants, True, "ok", int(service.spend()["spent_minor"]))
    except Exception as error:  # provider failures are an allowed fallback for this optional loop
        return MutationResult((), False, type(error).__name__, int(service.spend()["spent_minor"]))
    finally:
        await provider.aclose()


def mutate_with_nova(
    prompt: str,
    *,
    env_path: str | Path | None = None,
    cap_minor: int = 300,
) -> MutationResult:
    """Ask Nova for payload variants, capped at the supplied minor-unit budget."""
    if cap_minor < 1 or cap_minor > 300:
        raise ValueError("the R7b mutation cap must be between 1 and 300 cents")
    selected = (
        Path(env_path)
        if env_path is not None
        else Path(__file__).resolve().parents[4] / "deploy" / ".env"
    )
    return asyncio.run(_run(prompt, selected, cap_minor))


__all__ = ["MutationResult", "mutate_with_nova"]
