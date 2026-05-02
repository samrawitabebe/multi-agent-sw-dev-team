from typing import Any

from agent_framework import WorkflowContext
from pydantic import ValidationError

from models import WorkflowState
from utils.logging import log

WORKFLOW_STATE: str = "workflow_state"


class WorkflowStateCorrupted(RuntimeError):
    """
    Raised when a checkpointed WorkflowState fails to deserialize.
    """


def get_workflow_state(ctx: WorkflowContext[Any]) -> WorkflowState:
    raw_state = ctx.get_state(WORKFLOW_STATE)
    if not raw_state:
        # No state yet — first activation. Fresh state is the right default.
        return WorkflowState()
    try:
        return WorkflowState.model_validate(raw_state)
    except ValidationError as e:
        log.error(
            f"WorkflowState deserialization failed: {e}. "
            "The checkpoint is corrupt or incompatible with the current schema. "
            "Refusing to silently start fresh — restart the workflow from scratch "
            "or migrate the checkpoint."
        )
        raise WorkflowStateCorrupted(str(e)) from e


def set_workflow_state(ctx: WorkflowContext[Any], state: WorkflowState) -> None:
    ctx.set_state(WORKFLOW_STATE, state.model_dump())
