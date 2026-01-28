import pytest
from ..agents import Developer
from config import get_client
from models import UserStory, CodeIncrement
from agent_framework import WorkflowBuilder


@pytest.mark.asyncio
async def test_developer_code_generation():
    client = get_client()
    dev = Developer(client=client)

    story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["Return 200 OK", "JSON body matches spec"],
    )

    builder = WorkflowBuilder()
    builder.set_start_executor(dev)
    workflow = builder.build()

    print("\nTesting Developer Code Generation")

    found_artifact = False
    async for event in workflow.run_stream(story):
        if hasattr(event, "data") and isinstance(event.data, list):
            for item in event.data:
                if isinstance(item, CodeIncrement):
                    assert "def" in item.source_code
                    assert "import" in item.source_code or "FastAPI" in item.source_code
                    print(
                        f"[Test Passed]: Dev generated {len(item.source_code)} characters of code."
                    )
                    found_artifact = True

    assert found_artifact, "Developer should have produced a CodeIncrement artifact."
