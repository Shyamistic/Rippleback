"""The public ops MCP endpoint SEED's assistant connects to (W29).

Contract: contracts/ops_mcp.md. A stateless Streamable HTTP MCP server on `/mcp` with no
authentication. Every tool calls an `OpsBackend` (the port in `backend.py`); a tool appears in
`tools/list` only when its feature flag is on and the configured backend really serves it.
Results are bounded and paginated, long work runs as a job polled with `get_job`, and document
bodies are neutralised before they reach the judge's assistant.
"""

__all__: list[str] = []
