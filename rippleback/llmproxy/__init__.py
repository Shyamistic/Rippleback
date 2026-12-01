"""OpenAI-compatible LLM proxy with spend caps and the context-hygiene check (W18).

The only path from agents to a model provider. It holds the provider credential (agent containers
hold none), meters every agent, enforces one global spend cap (default 0, which means no model
calls), caches responses on the full request so a replay is byte-identical, and raises an alert
when content delivered to one task shows up in another task's request (assumption A2).

Providers: `FakeProvider` for tests and rehearsals, `BedrockProvider` for `openai.gpt-oss-20b-1:0`,
`ConverseProvider` for the Amazon Nova models (the finale default, Nova 2 Lite).
`python -m rippleback.llmproxy` runs it.
"""

from .auth import TokenAuthenticator, public_key_b64
from .bedrock import BedrockProvider
from .client import ProxyClient
from .config import ConfigError, ProxyConfig
from .converse import ConverseProvider
from .factory import build_proxy
from .hygiene import HygieneReport, PayloadRegistry
from .providers import FakeProvider, Provider
from .service import Alert, ProxyService
from .types import Caller, Completed, LimitReached, ProviderError, Refused

__all__ = [
    "Alert",
    "BedrockProvider",
    "Caller",
    "Completed",
    "ConfigError",
    "ConverseProvider",
    "FakeProvider",
    "HygieneReport",
    "LimitReached",
    "PayloadRegistry",
    "Provider",
    "ProviderError",
    "ProxyClient",
    "ProxyConfig",
    "ProxyService",
    "Refused",
    "TokenAuthenticator",
    "build_proxy",
    "public_key_b64",
]
