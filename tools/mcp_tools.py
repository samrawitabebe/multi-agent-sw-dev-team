"""
MCP tool factories.

Each agent receives a `MCPStdioTool` wired to GitHub's official MCP server
(https://github.com/github/github-mcp-server), run as a Docker subprocess
over stdio. Toolsets are scoped per role via the server's `GITHUB_TOOLSETS`
env var so the LLM only sees the tools its role actually needs.
"""

import os

from agent_framework import MCPStdioTool

from config import GITHUB_TOKEN

GITHUB_MCP_IMAGE = os.getenv("GITHUB_MCP_IMAGE", "ghcr.io/github/github-mcp-server")

TOOLSETS: dict[str, str] = {
    "developer": "repos,pull_requests",
    "reviewer": "pull_requests",
    "qa": "pull_requests,actions",
    "devops": "repos,pull_requests,actions",
}

_ALWAYS_ON = "context"


def github_mcp_tool(role: str) -> MCPStdioTool:
    """Return an MCPStdioTool exposing the GitHub toolsets allocated to `role`."""
    if role not in TOOLSETS:
        raise ValueError(f"Unknown role '{role}'. Known roles: {sorted(TOOLSETS)}")
    if not GITHUB_TOKEN:
        raise RuntimeError("GITHUB_TOKEN is not set. Add it to .env to use the GitHub MCP tool.")

    toolsets = f"{TOOLSETS[role]},{_ALWAYS_ON}"
    return MCPStdioTool(
        name=f"github_{role}",
        command="docker",
        args=[
            "run",
            "-i",
            "--rm",
            "-e",
            "GITHUB_PERSONAL_ACCESS_TOKEN",
            "-e",
            f"GITHUB_TOOLSETS={toolsets}",
            GITHUB_MCP_IMAGE,
        ],
        env={"GITHUB_PERSONAL_ACCESS_TOKEN": GITHUB_TOKEN},
        description=f"GitHub tools scoped to toolsets: {toolsets}",
    )
