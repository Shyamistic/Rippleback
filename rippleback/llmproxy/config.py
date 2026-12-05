"""Proxy configuration, read from the environment of the proxy container only (W18).

This module is the only place that reads the provider credential (`RB_LLM_API_KEY`). Agent
containers never get it: compose gives it to the proxy service alone, and `tests/llmproxy` checks
that no other module under `rippleback/` or `agents/` names it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

NANO_PER_MINOR: Final = 10_000_000  # one cent of USD in nano-USD
BEDROCK_MODEL: Final = "openai.gpt-oss-20b-1:0"
# USD per million tokens, Standard tier, us-east-1 (addendum section 2.3): 0.07 in, 0.30 out.
STANDARD_INPUT_NANO: Final = 70
STANDARD_OUTPUT_NANO: Final = 300

NOVA_MODEL: Final = "global.amazon.nova-2-lite-v1:0"
NOVA_FALLBACK_MODEL: Final = "apac.amazon.nova-lite-v1:0"
NOVA_REGION: Final = "ap-south-1"
# The bound used for any model whose price is not in PRICES: USD 1 per million input tokens and
# USD 5 per million output tokens, well above any Nova or gpt-oss list price, so the spend cap errs
# on the safe side.
BOUND_INPUT_NANO: Final = 1000
BOUND_OUTPUT_NANO: Final = 5000


@dataclass(frozen=True, slots=True)
class Price:
    """nano-USD per token, and where the figure comes from."""

    input_nano: int
    output_nano: int
    source: str


PRICES: Final[dict[str, Price]] = {
    "openai.gpt-oss-20b-1:0": Price(
        STANDARD_INPUT_NANO,
        STANDARD_OUTPUT_NANO,
        "addendum section 2.3, Standard tier, us-east-1 (0.07 and 0.30 USD per million tokens)",
    ),
}
"""Per-model prices. The Nova models are deliberately absent: their ap-south-1 list prices have not
been checked against the AWS price list, so they are metered at the bound above. Add an entry only
with a source."""


def price_for(model: str) -> Price:
    return PRICES.get(
        model,
        Price(
            BOUND_INPUT_NANO,
            BOUND_OUTPUT_NANO,
            "unverified: the safe upper bound of USD 1 in and USD 5 out per million tokens",
        ),
    )


class ConfigError(ValueError):
    """The environment does not describe a usable proxy."""


@dataclass(frozen=True)
class ProxyConfig:
    provider: Literal["fake", "bedrock", "bedrock-converse"] = "fake"
    model: str = BEDROCK_MODEL
    fallback_model: str | None = None
    """Tried when `model` cannot answer (Converse provider only)."""
    region: str = "us-east-1"
    endpoint: str | None = None
    service_tier: Literal["default", "flex"] = "default"
    api_key: str | None = field(default=None, repr=False)
    spend_cap_minor: int = 0
    task_cap_minor: int = 0
    """The most one task may spend, in minor units; 0 means no per-task cap (R9)."""
    currency: str = "USD"
    input_nano_per_token: int = STANDARD_INPUT_NANO
    output_nano_per_token: int = STANDARD_OUTPUT_NANO
    default_max_output_tokens: int = 4096
    gateway_id: str = "rb-gw-dev-1"
    token_public_key: str | None = None
    admin_token: str | None = field(default=None, repr=False)
    cache_dir: str | None = None
    min_span_chars: int = 16
    timeout_s: float = 60.0

    @property
    def endpoint_url(self) -> str:
        return (self.endpoint or f"https://bedrock-runtime.{self.region}.amazonaws.com").rstrip("/")

    @property
    def cap_nano(self) -> int:
        return self.spend_cap_minor * NANO_PER_MINOR

    @property
    def task_cap_nano(self) -> int:
        return self.task_cap_minor * NANO_PER_MINOR

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ProxyConfig:
        provider = env.get("RB_LLM_PROVIDER", "fake").strip().lower()
        if provider not in ("fake", "bedrock", "bedrock-converse"):
            raise ConfigError("RB_LLM_PROVIDER must be fake, bedrock or bedrock-converse")
        converse = provider == "bedrock-converse"
        tier = env.get("RB_LLM_SERVICE_TIER", "default").strip().lower()
        if tier not in ("default", "flex"):
            raise ConfigError("RB_LLM_SERVICE_TIER must be default (Standard) or flex")
        currency = env.get("RB_GLOBAL_LLM_SPEND_CURRENCY", "USD").strip().upper()
        if currency != "USD":
            raise ConfigError(
                "the proxy prices tokens in USD; set RB_GLOBAL_LLM_SPEND_CURRENCY=USD"
            )
        try:
            cap = int(env.get("RB_GLOBAL_LLM_SPEND_CAP", "0") or "0")
        except ValueError as error:
            raise ConfigError("RB_GLOBAL_LLM_SPEND_CAP must be an integer") from error
        if cap < 0:
            raise ConfigError("RB_GLOBAL_LLM_SPEND_CAP must not be negative")
        try:
            task_cap = int(env.get("RB_TASK_LLM_SPEND_CAP", "0") or "0")
        except ValueError as error:
            raise ConfigError("RB_TASK_LLM_SPEND_CAP must be an integer") from error
        if task_cap < 0:
            raise ConfigError("RB_TASK_LLM_SPEND_CAP must not be negative")
        key = env.get("RB_LLM_API_KEY") or None
        if provider != "fake" and key is None:
            raise ConfigError(f"RB_LLM_PROVIDER={provider} needs RB_LLM_API_KEY in the proxy")
        model = env.get("RB_LLM_MODEL") or (NOVA_MODEL if converse else BEDROCK_MODEL)
        named = env.get("RB_LLM_FALLBACK_MODEL") or NOVA_FALLBACK_MODEL
        fallback = None if not converse or named.lower() == "none" else named
        prices = [price_for(m) for m in (model, fallback) if m]
        dearest_in = max(p.input_nano for p in prices)
        dearest_out = max(p.output_nano for p in prices)
        return cls(
            provider=provider,  # type: ignore[arg-type]
            model=model,
            fallback_model=fallback,
            region=env.get("RB_LLM_BEDROCK_REGION") or (NOVA_REGION if converse else "us-east-1"),
            endpoint=env.get("RB_LLM_BEDROCK_ENDPOINT") or None,
            service_tier=tier,  # type: ignore[arg-type]
            api_key=key,
            spend_cap_minor=cap,
            task_cap_minor=task_cap,
            currency=currency,
            input_nano_per_token=dearest_in,
            output_nano_per_token=dearest_out,
            gateway_id=env.get("RB_GATEWAY_ID", "rb-gw-dev-1"),
            token_public_key=env.get("RB_TOKEN_PUBLIC_KEY") or None,
            admin_token=env.get("RB_LLMPROXY_ADMIN_TOKEN") or None,
            cache_dir=env.get("RB_LLMPROXY_CACHE_DIR") or None,
        )
