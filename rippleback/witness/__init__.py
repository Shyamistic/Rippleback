"""The head-hash witness (W23): a separate process that countersigns ledger head hashes.

It has its own Ed25519 key, its own storage and a read-only view of the ledger. It imports nothing
else from `rippleback`, so it runs in its own container from this one package. See docs/WITNESS.md.
"""
