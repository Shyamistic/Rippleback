# Connect your AI to Rippleback

Endpoint: `https://rippleback-35-154-156-136.sslip.io/mcp`. Streamable HTTP, no key, no login, public.
Backup URL (same server, its own TLS certificate, served by Caddy as a second hostname): `https://rippleback-35-154-156-136.nip.io/mcp`. Use it only if the primary name does not resolve for you.
Check it first: `curl https://rippleback-35-154-156-136.sslip.io/healthz` answers `{"status":"ok", ...}`.

| Your client | File here | Where it goes |
|---|---|---|
| Generic (SEED's config file) | [`mcp.json`](mcp.json) | Any client that reads `mcpServers` with `"type": "http"`. |
| Claude Desktop | [`claude_desktop/claude_desktop_config.json`](claude_desktop/claude_desktop_config.json) | Merge into `%APPDATA%\Claude\claude_desktop_config.json` (Windows) or `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS). Needs Node 20 or later: it runs `npx mcp-remote`. Restart Claude Desktop. |
| VS Code | [`vscode/mcp.json`](vscode/mcp.json) | Save as `.vscode/mcp.json` in a workspace, or run the command "MCP: Open User Configuration". Press Start above the server entry. |
| Cursor | [`cursor/mcp.json`](cursor/mcp.json) | Save as `.cursor/mcp.json` in a project, or `~/.cursor/mcp.json` for all projects. |
| Claude.ai (web) | steps below | Custom connector. |
| ChatGPT | steps below | Developer mode, custom MCP server. |

The four JSON files hold the same single URL. `tests/test_mcp_configs.py` fails when any of them, or
`SUBMISSION.md`, `docs/JUDGE_GUIDE.md`, `docs/TOOLS.md` or `CHECKPOINT.md`, names another URL than
`docs/CONNECT.md`. `python mcp/check_endpoint.py` checks the live server (see [MCP_CHECK.md](MCP_CHECK.md)).

## Claude.ai: custom connector

Anthropic's article: <https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp>.

1. Open Claude on the web (or Claude Desktop), then Customize, then Connectors. Older builds: Settings, then Connectors.
2. Choose Add custom connector. On Team and Enterprise plans an Owner adds it first.
3. Name it `Rippleback` and paste `https://rippleback-35-154-156-136.sslip.io/mcp`.
4. Leave every OAuth and authentication field empty: the endpoint has none. Add it.
5. In a chat, press `+`, then Connectors, and switch Rippleback on.
6. Ask: "Call get_system_health and tell me which backend you are talking to."

Claude connects from Anthropic's servers to port 443, which this endpoint serves publicly. Plans differ in
how many custom connectors they allow. We have not run a session from Claude.ai ourselves.

## ChatGPT: developer mode, custom MCP server

OpenAI's guide: <https://developers.openai.com/api/docs/guides/developer-mode>.

1. Use ChatGPT on the web, not the mobile app. If your account still shows it, turn on Settings, Security and Login, Developer mode.
2. Open <https://chatgpt.com/plugins>, press the plus button, then Add custom MCP server.
3. Name it `Rippleback`, set Connection to Server URL, and paste `https://rippleback-35-154-156-136.sslip.io/mcp`.
4. Set Authentication to **No authentication**.
5. Tick "I understand and want to continue", then Create as a plugin, and install it.
6. In a chat, type `@` and pick the plugin. Say "use the Rippleback plugin" in your first message so ChatGPT does not pick its own tools.
7. ChatGPT asks for confirmation before each tool that is not marked read-only. Approve them for the demo.

If "Add custom MCP server" is missing, the plan or workspace role does not allow it. We have not run a
session from ChatGPT ourselves.

## What you get

`get_system_health` returns `backend`: `gateway` on the public endpoint since 7 Dec 2026 (the real stack, 29 tools, ten agents in containers, a mock bank and mock mail), and `simulation` only if we fall back to the 20-tool build. Judges may reset the shared demo world freely with `reset_demo_data`. [docs/JUDGE_GUIDE.md](../docs/JUDGE_GUIDE.md) says what to ask for in each case.
