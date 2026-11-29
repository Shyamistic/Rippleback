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


class ConfigError(ValueError):
    """The environment does not describe a usable proxy."""


@dataclass(frozen=True)
class ProxyConfig:
    provider: Literal["fake", "bedrock"] = "fake"
    model: str = BEDROCK_MODEL
    region: str = "us-east-1"
    endpoint: str | None = None
    service_tier: Literal["default", "flex"] = "default"
    api_key: str | None = field(default=None, repr=False)
    spend_cap_minor: int = 0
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

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ProxyConfig:
        provider = env.get("RB_LLM_PROVIDER", "fake").strip().lower()
        if provider not in ("fake", "bedrock"):
            raise ConfigError("RB_LLM_PROVIDER must be fake or bedrock")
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
        key = env.get("RB_LLM_API_KEY") or None
        if provider == "bedrock" and key is None:
            raise ConfigError("RB_LLM_PROVIDER=bedrock needs RB_LLM_API_KEY in the proxy container")
        return cls(
            provider=provider,  # type: ignore[arg-type]
            model=env.get("RB_LLM_MODEL", BEDROCK_MODEL),
            region=env.get("RB_LLM_BEDROCK_REGION", "us-east-1"),
            endpoint=env.get("RB_LLM_BEDROCK_ENDPOINT") or None,
            service_tier=tier,  # type: ignore[arg-type]
            api_key=key,
            spend_cap_minor=cap,
            currency=currency,
            gateway_id=env.get("RB_GATEWAY_ID", "rb-gw-dev-1"),
            token_public_key=env.get("RB_TOKEN_PUBLIC_KEY") or None,
            admin_token=env.get("RB_LLMPROXY_ADMIN_TOKEN") or None,
            cache_dir=env.get("RB_LLMPROXY_CACHE_DIR") or None,
        )
