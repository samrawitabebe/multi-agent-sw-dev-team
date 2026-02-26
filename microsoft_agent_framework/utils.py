from typing import Any
from agent_framework import WorkflowContext


CURRENT_ARTIFACT: str = "current_artifact"
CURRENT_STORY: str = "current_story"
PENDING_STORIES: str = "pending_stories"


def get_current_artifact(ctx: WorkflowContext[Any]) -> dict:
    try:
        return ctx.get_state(CURRENT_ARTIFACT)
    except KeyError:
        return {}


def get_current_story(ctx: WorkflowContext[Any]) -> dict:
    try:
        return ctx.get_state(CURRENT_STORY)
    except KeyError:
        return {}
