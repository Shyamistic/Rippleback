"""Build the proxy from its configuration (W18)."""

from __future__ import annotations

from starlette.applications import Starlette

from .app import build_app
from .auth import TokenAuthenticator
from .bedrock import BedrockProvider
from .config import ProxyConfig
from .converse import ConverseProvider
from .providers import FakeProvider, Provider
from .service import AlertSink, ProxyService


def make_provider(config: ProxyConfig) -> Provider:
    if config.provider == "bedrock":
        return BedrockProvider(config)
    if config.provider == "bedrock-converse":
        return ConverseProvider(config)
    return FakeProvider()


def build_proxy(
    config: ProxyConfig,
    provider: Provider | None = None,
    sinks: list[AlertSink] | None = None,
) -> tuple[Starlette, ProxyService]:
    chosen = provider or make_provider(config)
    service = ProxyService.build(config, chosen, sinks=sinks)
    authenticator = TokenAuthenticator(config.token_public_key, config.gateway_id)
    return build_app(service, authenticator, chosen.aclose), service
