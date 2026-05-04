"""
Smoke test for the GitHub MCP tool.

Requires:
  - Docker running locally
  - GITHUB_TOKEN set in .env (with repo, workflow, write:packages scopes)

Usage:
    python debug_mcp.py [role]

Connects the chosen role's MCPStdioTool to github-mcp-server, prints the
tool list the LLM would see, and calls `get_me` to confirm the token is
accepted end-to-end.
"""

import asyncio
import json
import sys
import traceback

from tools.mcp_tools import TOOLSETS, github_mcp_tool


async def run(role: str, detail: str | None = None) -> int:
    tool = github_mcp_tool(role)
    async with tool:
        functions = list(tool.functions)
        print(f"Role '{role}' — toolsets: {TOOLSETS[role]} (+ context)")
        print(f"Exposed functions ({len(functions)}):")
        for fn in functions:
            print(f"  - {fn.name}")

        if detail:
            match = next((f for f in functions if f.name == detail), None)
            if match is None:
                print(f"\nNo function named '{detail}' in this role.")
            else:
                print(f"\nSpec for '{detail}':")
                print(json.dumps(match.to_json_schema_spec(), indent=2, default=str))
            return 0

        print("\nCalling get_me ...")
        result = await tool.call_tool("get_me")
        if isinstance(result, list):
            for item in result:
                text = getattr(item, "text", None)
                print(text if text is not None else item)
        else:
            print(result)
    return 0


def main() -> int:
    role = sys.argv[1] if len(sys.argv) > 1 else "bootstrap"
    detail = sys.argv[2] if len(sys.argv) > 2 else None
    try:
        return asyncio.run(run(role, detail))
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
