from typing import Any
from agent_framework import WorkflowContext

from pathlib import Path


CURRENT_ARTIFACT: str = "current_artifact"
CURRENT_STORY: str = "current_story"
PENDING_STORIES: str = "pending_stories"


async def get_current_artifact(ctx: WorkflowContext[Any]) -> dict:
    try:
        return await ctx.get_shared_state(CURRENT_ARTIFACT)
    except KeyError:
        return {}


async def get_current_story(ctx: WorkflowContext[Any]) -> dict:
    try:
        return await ctx.get_shared_state(CURRENT_STORY)
    except KeyError:
        return {}


async def get_current_workspace_code() -> dict[str, str]:
    """Reads the local disk and returns a dict of {filepath: content}."""
    project_root = Path("build_output/current_project")
    if not project_root.exists():
        return {}

    workspace = {}
    valid_extensions = {".py", ".txt", ".yaml", ".yml", ".sql", "Dockerfile"}

    for path in project_root.rglob("*"):
        if path.is_file() and (
            path.suffix in valid_extensions or path.name == "Dockerfile"
        ):
            # Don't read virtual envs or caches
            if any(part in path.parts for part in ["venv", "__pycache__", ".git"]):
                continue
            relative_path = str(path.relative_to(project_root))
            workspace[relative_path] = path.read_text()

    return workspace
