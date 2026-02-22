from typing import Any
from agent_framework import WorkflowContext


CURRENT_ARTIFACT: str = "current_artifact"
CURRENT_STORY: str = "current_story"
PENDING_STORIES: str = "pending_stories"


async def get_current_artifact(ctx: WorkflowContext[Any]) -> dict:
    try:
        return await ctx.get_shared_state(CURRENT_ARTIFACT)  # type: ignore
    except KeyError:
        return {}


async def get_current_story(ctx: WorkflowContext[Any]) -> dict:
    try:
        return await ctx.get_shared_state(CURRENT_STORY)  # type: ignore
    except KeyError:
        return {}
