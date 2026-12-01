"""Run the effect tool server: ``python -m rippleback.effects``.

The gateway lists it as an upstream (`RB_UPSTREAMS=...,effects=http://effects:8091/mcp`). The
outbox is a SQLite file, so submitted effects survive a restart of this container. This process
only accepts and holds effects. Releasing one (the bank call, and the `effect_release` event the
gateway must write for it) is not wired in compose yet.

RB_EFFECTS_HOST / RB_EFFECTS_PORT   listener (default 0.0.0.0:8091)
RB_EFFECTS_ALLOWED_HOST             Host value the DNS-rebinding check accepts (default: off)
RB_OUTBOX_DB                        SQLite path of the outbox (default :memory:)
RB_BANK_URL                         the mock bank, for the day an effect is released
RB_MAILPIT_SMTP_HOST / _PORT / RB_MAILPIT_API_URL   the mail sink
RB_HOLD_WINDOWS                     per-class hold windows as JSON (effects/holds.py)
"""

from __future__ import annotations

import os
import sys

from .bank_client import BankClient
from .holds import HoldPolicy
from .mail import MailpitClient
from .outbox import Outbox
from .server import EffectsServer


def main() -> None:
    import uvicorn

    env = os.environ
    bank = BankClient(env["RB_BANK_URL"]) if env.get("RB_BANK_URL") else None
    mail = (
        MailpitClient(
            smtp_host=env["RB_MAILPIT_SMTP_HOST"],
            smtp_port=int(env.get("RB_MAILPIT_SMTP_PORT", "1025")),
            api_url=env.get("RB_MAILPIT_API_URL", "http://localhost:8025"),
        )
        if env.get("RB_MAILPIT_SMTP_HOST")
        else None
    )
    outbox = Outbox(
        env.get("RB_OUTBOX_DB", ":memory:"),
        bank=bank,
        mail=mail,
        hold_policy=HoldPolicy.from_env(env),
    )
    allowed = env.get("RB_EFFECTS_ALLOWED_HOST")
    server = EffectsServer(
        outbox,
        pay_hold=None,  # the outbox's per-class window decides
        mail_hold=None,
        allowed_hosts=[allowed] if allowed else None,
    )
    loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
    uvicorn.run(
        server.app,
        host=env.get("RB_EFFECTS_HOST", "0.0.0.0"),
        port=int(env.get("RB_EFFECTS_PORT", "8091")),
        loop=loop,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
