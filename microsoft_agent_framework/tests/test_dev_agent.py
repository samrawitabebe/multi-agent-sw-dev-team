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
                    assert item.files, "Developer returned empty files dict"

                    all_source_code = "\n".join(item.files.values())

                    assert "def" in all_source_code
                    assert "FastAPI" in all_source_code or "import" in all_source_code

                    print(
                        f"[Test Passed]: Dev generated {len(item.files)} source files "
                        f"and {len(item.tests)} test files."
                    )
                    found_artifact = True

    assert found_artifact, "Developer should have produced a CodeIncrement artifact."
