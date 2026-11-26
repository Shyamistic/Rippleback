"""Effect registry, outbox with hold windows, bank and mail clients (W04, W19).

Contract: contracts/tools.md section 6. Every effect is classified idempotent, reversible,
compensable or irreversible; an unregistered tool defaults to irreversible and is held.
"""

__all__: list[str] = []
