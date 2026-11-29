"""Run the proxy: `python -m rippleback.llmproxy` (settings in config.py, from the environment)."""

from __future__ import annotations

import logging
import os
import sys

import uvicorn

from .config import ProxyConfig
from .factory import build_proxy


def main() -> None:
    config = ProxyConfig.from_env(os.environ)
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, force=True)
    app, _ = build_proxy(config)
    # The credential is never logged: ProxyConfig hides it from repr and nothing prints it.
    logging.info(
        "llmproxy starting: provider=%s model=%s tier=%s cap_minor=%s endpoint=%s",
        config.provider,
        config.model,
        config.service_tier,
        config.spend_cap_minor,
        config.endpoint_url if config.provider == "bedrock" else "-",
    )
    uvicorn.run(
        app,
        host=os.environ.get("RB_LLMPROXY_HOST", "0.0.0.0"),
        port=int(os.environ.get("RB_LLMPROXY_PORT", "8080")),
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
