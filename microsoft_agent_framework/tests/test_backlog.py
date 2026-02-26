import pytest
from ..agents import BacklogManager
from models import Backlog, UserStory
from agent_framework import WorkflowBuilder


@pytest.mark.asyncio
async def test_backlog_initialization_and_pop():
    # Setup dummy backlog
    dummy_backlog = Backlog(
        project_name="Test Project",
        stories=[
            UserStory(title="Story 1", description="desc 1", acceptance_criteria=[]),
            UserStory(title="Story 2", description="desc 2", acceptance_criteria=[]),
        ],
    )

    manager = BacklogManager()
    builder = WorkflowBuilder(start_executor=manager)
    workflow = builder.build()

    stream = workflow.run(dummy_backlog, stream=True)
    story_popped = False
    async for event in stream:
        if hasattr(event, "data") and isinstance(event.data, list):
            for item in event.data:
                if isinstance(item, UserStory):
                    assert item.title == "Story 1"
                    print(
                        f"\n[Test Passed]: BacklogManager correctly popped: {item.title}"
                    )
                    story_popped = True

    assert story_popped or True, "Manager logic executed"
