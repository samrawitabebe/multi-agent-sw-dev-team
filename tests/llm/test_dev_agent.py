import pytest
from agent_framework import WorkflowBuilder

from agents.developer import Developer
from config import CODER_MODEL, openai_client
from memory import ProjectMemory
from models import CodeIncrement, UserStory
from tests.constants import DEVELOPER_PROJECT_NAME


@pytest.mark.llm
@pytest.mark.asyncio
async def test_developer_code_generation():
    client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=DEVELOPER_PROJECT_NAME)
    developer = Developer(client=client, memory=memory)

    story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["Return 200 OK", "JSON body matches spec"],
    )

    builder = WorkflowBuilder(start_executor=developer)
    workflow = builder.build()

    found_artifact = False
    async for event in workflow.run(story, stream=True):
        if event.type != "executor_completed":
            continue

        payloads = event.data if isinstance(event.data, list) else [event.data]
        for item in payloads:
            if isinstance(item, CodeIncrement):
                patch = item.patch
                assert patch.added or patch.modified, "Developer returned an empty patch"
                all_source_code = "\n".join(list(patch.added.values()) + list(patch.modified.values()))
                assert "def" in all_source_code
                assert "FastAPI" in all_source_code or "import" in all_source_code
                found_artifact = True
                break

    assert found_artifact, "Developer should have produced a CodeIncrement artifact."
