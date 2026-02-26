import pytest
from ..agents import Developer
from config import openai_chat_client
from models import UserStory, CodeIncrement
from agent_framework import WorkflowBuilder


@pytest.mark.asyncio
async def test_developer_code_generation():
    client = openai_chat_client()
    developer = Developer(client=client)

    story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["Return 200 OK", "JSON body matches spec"],
    )

    builder = WorkflowBuilder(start_executor=developer)
    workflow = builder.build()

    print("\nTesting Developer Code Generation")
    stream = workflow.run(story, stream=True)

    found_artifact = False
    async for event in stream:
        if event.type == "executor_completed" and event.data:
            for item in event.data:
                if isinstance(item, CodeIncrement):
                    patch = item.patch
                    assert patch.added or patch.modified, (
                        "Developer returned an empty patch"
                    )
                    all_source_code = "\n".join(
                        list(patch.added.values()) + list(patch.modified.values())
                    )

                    assert "def" in all_source_code
                    assert "FastAPI" in all_source_code or "import" in all_source_code

                    print(
                        f"[Test Passed]: Dev generated {len(patch.added)} new files "
                        f"and modified {len(patch.modified)} files."
                    )
                    found_artifact = True

    assert found_artifact, "Developer should have produced a CodeIncrement artifact."
