"""Receipt builder, Merkle roots and Ed25519 signing (W09).

Contract: contracts/receipt.schema.json and contracts/bundle.md. The receipt must be checkable by
rb-verify without any Rippleback code, so nothing in it may refer to internals.
"""

__all__: list[str] = []
