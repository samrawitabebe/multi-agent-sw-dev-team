from typing import Any

from agent_framework import WorkflowContext

from models import WorkflowState
from utils.logging import log

WORKFLOW_STATE: str = "workflow_state"


def get_workflow_state(ctx: WorkflowContext[Any]) -> WorkflowState:
    try:
        raw_state = ctx.get_state(WORKFLOW_STATE)
        if not raw_state:
            return WorkflowState()
        return WorkflowState.model_validate(raw_state)
    except Exception as e:
        log.error(f"Failed to deserialize WorkflowState ({e}) — starting fresh.")
        return WorkflowState()


def set_workflow_state(ctx: WorkflowContext[Any], state: WorkflowState) -> None:
    ctx.set_state(WORKFLOW_STATE, state.model_dump())
