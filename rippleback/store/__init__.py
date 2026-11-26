"""Versioned record store and its MCP tool server (W02).

Contract: contracts/tools.md sections 4 and 8. Every read, predicate read and write is captured
with its versions; writes state their base version and blind writes are refused.
"""

__all__: list[str] = []
