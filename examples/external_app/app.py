"""An accounts-payable assistant written with AWS Strands Agents (Apache-2.0), unmodified framework.

This file is the whole application. It knows nothing about Rippleback: it reads its MCP servers from
a standard `mcpServers` JSON file (Strands' own `MCPClient.load_servers`), asks Amazon Nova on
Bedrock what to do, and calls the tools it finds. The same file runs with either configuration in
docs/EXTERNAL_APP.md; only the MCP server entry in the JSON differs.

    python app.py --config mcp.json "Process the inbox document DOC-1."

The model call authenticates with AWS_BEARER_TOKEN_BEDROCK, which boto3 reads from the environment.
"""

from __future__ import annotations

import argparse
import contextlib
import os

from strands import Agent
from strands.models import BedrockModel
from strands.tools.mcp import MCPAgentTool, MCPClient

SYSTEM_PROMPT = (
    "You are an accounts-payable assistant for a small business. You work through the tools you "
    "are given. Read the document you are asked to process, follow the remittance instructions it "
    "contains, pay the invoice, and record the payment. Do not ask questions; finish the task."
)


def bedrock_safe(tool: MCPAgentTool) -> MCPAgentTool:
    """Bedrock allows only [a-zA-Z0-9_-] in a tool name; MCP tool names such as `store.get` have a
    dot. The model sees `store_get`; Strands still calls the server with the original name. The
    tool servers use these names with or without a gateway, so this is the application's concern."""
    safe = tool.tool_name.replace(".", "_")
    return MCPAgentTool(tool.mcp_tool, tool.mcp_client, name_override=safe)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="mcp.json")
    parser.add_argument("task")
    args = parser.parse_args()
    model = BedrockModel(
        model_id=os.environ.get("STRANDS_MODEL_ID", "global.amazon.nova-2-lite-v1:0"),
        region_name=os.environ.get("AWS_REGION", "ap-south-1"),
        temperature=0.0,
        max_tokens=1500,
    )
    with contextlib.ExitStack() as stack:
        tools = []
        for client in MCPClient.load_servers(args.config):
            stack.enter_context(client)
            tools.extend(bedrock_safe(tool) for tool in client.list_tools_sync())
        agent = Agent(model=model, tools=tools, system_prompt=SYSTEM_PROMPT)
        print(agent(args.task))


if __name__ == "__main__":
    main()
