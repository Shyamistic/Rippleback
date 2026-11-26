"""Repair: plan, preview, approve, execute, verify (W08).

Contract: contracts/strategy.md. Restores, compensates, cancels and redoes only the damage set,
with fresh contexts, as-of reads and new idempotency keys. Running repair twice is a no-op.
"""

__all__: list[str] = []
