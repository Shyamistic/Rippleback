"""The MCP config files and the guides name the one documented endpoint, and nothing else.

SEED tests the connection from the config file before the finale. A config with a mistyped URL
fails there and nowhere else, so this test fails when any config or guide names a different URL.
`mcp/check_endpoint.py` is the live check (Inspector CLI and the Python SDK); this test is offline.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MCP = ROOT / "mcp"
URL = re.compile(r"https?://[^\s\"'`)<>\]]+")
ENDPOINT_PATH = "/mcp"


def _documented_endpoint() -> str:
    """The endpoint docs/CONNECT.md documents: the one URL it gives that ends in /mcp."""
    text = (ROOT / "docs" / "CONNECT.md").read_text(encoding="utf-8")
    found = {u for u in URL.findall(text) if u.endswith(ENDPOINT_PATH)}
    assert len(found) == 1, f"docs/CONNECT.md must document exactly one endpoint, found {found}"
    return found.pop()


def _backup_endpoint() -> str:
    """The same server under its nip.io name, listed in the instructions as the backup URL."""
    return _documented_endpoint().replace(".sslip.io", ".nip.io")


def _urls_in(path: Path) -> set[str]:
    return {u.rstrip(".,;") for u in URL.findall(path.read_text(encoding="utf-8"))}


def _config(path: str) -> dict[str, object]:
    data = json.loads((MCP / path).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_the_documented_endpoint_agrees_everywhere() -> None:
    endpoint = _documented_endpoint()
    assert endpoint.startswith("https://")
    for doc in ("docs/TOOLS.md", "CHECKPOINT.md", "SUBMISSION.md", "docs/JUDGE_GUIDE.md"):
        mcp_urls = {u for u in _urls_in(ROOT / doc) if u.endswith(ENDPOINT_PATH)}
        assert mcp_urls == {endpoint}, f"{doc} names {mcp_urls}, documented endpoint is {endpoint}"


def test_every_config_file_names_the_documented_endpoint() -> None:
    endpoint = _documented_endpoint()
    files = sorted(p for p in MCP.rglob("*") if p.suffix in {".json", ".md"})
    assert len(files) >= 5, "expected the config files and the instructions"
    for path in files:
        hosts = {u for u in _urls_in(path) if u.endswith(ENDPOINT_PATH)}
        allowed = {endpoint, _backup_endpoint()} if path.suffix == ".md" else {endpoint}
        assert hosts <= allowed, f"{path.relative_to(ROOT)} names {hosts - allowed}"
    for path in MCP.rglob("*.json"):
        assert _urls_in(path) == {endpoint}, f"{path.relative_to(ROOT)} must name {endpoint}"


def test_the_generic_config_has_the_shape_seed_asks_for() -> None:
    endpoint = _documented_endpoint()
    assert _config("mcp.json") == {"mcpServers": {"rippleback": {"type": "http", "url": endpoint}}}


def test_each_client_config_uses_that_clients_format() -> None:
    endpoint = _documented_endpoint()
    assert _config("vscode/mcp.json") == {
        "servers": {"rippleback": {"type": "http", "url": endpoint}}
    }
    assert _config("cursor/mcp.json") == {"mcpServers": {"rippleback": {"url": endpoint}}}
    assert _config("claude_desktop/claude_desktop_config.json") == {
        "mcpServers": {"rippleback": {"command": "npx", "args": ["-y", "mcp-remote", endpoint]}}
    }


def test_a_config_with_another_url_would_be_caught(tmp_path: Path) -> None:
    endpoint = _documented_endpoint()
    wrong = tmp_path / "mcp.json"
    wrong.write_text(json.dumps({"mcpServers": {"r": {"url": endpoint + "x"}}}), encoding="utf-8")
    assert _urls_in(wrong) != {endpoint}


def test_the_instructions_cover_the_two_hosted_clients() -> None:
    text = (MCP / "README.md").read_text(encoding="utf-8").lower()
    assert "claude.ai" in text
    assert "chatgpt" in text
