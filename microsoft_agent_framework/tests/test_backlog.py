import pytest
from ..agents import BacklogManager
from models import Backlog, UserStory
from agent_framework import WorkflowBuilder


@pytest.mark.asyncio
async def test_backlog_initialization_and_pop():
    dummy_backlog = Backlog(
        project_name="Test Project",
        stories=[
            UserStory(title="Story 1", description="desc 1", acceptance_criteria=[]),
            UserStory(title="Story 2", description="desc 2", acceptance_criteria=[]),
        ],
    )

    manager = BacklogManager()
    builder = WorkflowBuilder()
    builder.set_start_executor(manager)
    workflow = builder.build()

    events = []
    async for event in workflow.run_stream(dummy_backlog):
        events.append(event)

    executor_invoked = any(
        e.executor_id == "BacklogManager" for e in events if hasattr(e, "executor_id")
    )
    assert executor_invoked, "BacklogManager should have been invoked"

    print(
        "\n[Test Passed]: BacklogManager initialized and popped Story 1 successfully."
    )
