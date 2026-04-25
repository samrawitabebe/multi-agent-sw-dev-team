import pytest
from agent_framework import WorkflowBuilder

from agents.reviewer import Reviewer
from config import openai_client
from memory import ProjectMemory
from models import CodeIncrement, PatchSet, ReviewResult
from tests.constants import REVIEWER_PROJECT_NAME


@pytest.mark.llm
@pytest.mark.asyncio
async def test_reviewer_returns_review_result_when_story_context_missing():
    client = openai_client()
    memory = ProjectMemory(project_name=REVIEWER_PROJECT_NAME)
    reviewer = Reviewer(client=client, memory=memory)

    code = CodeIncrement(patch=PatchSet())

    builder = WorkflowBuilder(start_executor=reviewer)
    workflow = builder.build()

    found_output = False
    async for event in workflow.run(code, stream=True):
        if event.type != "executor_completed":
            continue

        payloads = event.data if isinstance(event.data, list) else [event.data]
        if any(isinstance(item, ReviewResult) for item in payloads):
            found_output = True
            break

    assert found_output, "Reviewer should emit a ReviewResult even when story context is missing."
