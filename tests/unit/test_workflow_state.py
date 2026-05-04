from unittest.mock import MagicMock

import pytest

from models import UserStory, WorkflowState
from utils.state import WORKFLOW_STATE, WorkflowStateCorrupted, get_workflow_state, set_workflow_state


def _ctx(raw_state=None):
    ctx = MagicMock()
    ctx.get_state.return_value = raw_state
    return ctx


@pytest.mark.unit
def test_get_state_returns_fresh_when_empty():
    state = get_workflow_state(_ctx(raw_state=None))
    assert isinstance(state, WorkflowState)
    assert state.revision_count == 0


@pytest.mark.unit
def test_get_state_deserializes_existing_state():
    story = UserStory(title="My Story", description="d", acceptance_criteria=[])
    existing = WorkflowState(current_story=story, revision_count=2)
    state = get_workflow_state(_ctx(raw_state=existing.model_dump()))
    assert state.revision_count == 2
    assert state.current_story.title == "My Story"


def test_get_state_preserves_revision_count():
    existing = WorkflowState(revision_count=5, max_bug_fixes=10)
    state = get_workflow_state(_ctx(raw_state=existing.model_dump()))
    assert state.revision_count == 5
    assert state.max_bug_fixes == 10


@pytest.mark.unit
def test_set_state_calls_ctx_with_correct_key():
    ctx = _ctx()
    state = WorkflowState(revision_count=3)
    set_workflow_state(ctx, state)
    ctx.set_state.assert_called_once_with(WORKFLOW_STATE, state.model_dump())


def test_set_and_get_roundtrip():
    storage = {}

    ctx = MagicMock()
    ctx.set_state.side_effect = lambda k, v: storage.update({k: v})
    ctx.get_state.side_effect = lambda k: storage.get(k)

    original = WorkflowState(revision_count=7)
    set_workflow_state(ctx, original)
    recovered = get_workflow_state(ctx)
    assert recovered.revision_count == 7


@pytest.mark.unit
def test_get_state_raises_on_corrupt_state():
    ctx = _ctx(raw_state={"revision_count": "not-an-int"})
    with pytest.raises(WorkflowStateCorrupted):
        get_workflow_state(ctx)


@pytest.mark.unit
def test_get_state_propagates_storage_errors():
    ctx = MagicMock()
    ctx.get_state.side_effect = RuntimeError("storage offline")
    with pytest.raises(RuntimeError, match="storage offline"):
        get_workflow_state(ctx)
