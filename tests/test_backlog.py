import pytest
from agent_framework import WorkflowBuilder

from agents.orchestration import BacklogManager
from models import Backlog, UserStory


@pytest.mark.asyncio
async def test_backlog_initialization_and_pop():
    dummy_backlog = Backlog(
        stories=[
            UserStory(title="Story 1", description="desc 1", acceptance_criteria=[]),
            UserStory(title="Story 2", description="desc 2", acceptance_criteria=[]),
        ],
    )

    manager = BacklogManager()
    builder = WorkflowBuilder(start_executor=manager)
    workflow = builder.build()

    story_popped = False
    async for event in workflow.run(dummy_backlog, stream=True):
        if event.type == "executor_completed" and isinstance(event.output, UserStory):
            assert event.output.title == "Story 1"
            story_popped = True

    assert story_popped, "BacklogManager should have popped and emitted Story 1"
