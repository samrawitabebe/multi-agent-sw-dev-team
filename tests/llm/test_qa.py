import pytest
from agent_framework import WorkflowBuilder

from agents.qa import QAEngineer
from agents.sandbox_planner import SandboxPlanner
from config import openai_client
from models import ReviewResult


@pytest.mark.llm
@pytest.mark.asyncio
async def test_qa_forwards_rejected_review_without_sandbox():
    client = openai_client()
    planner = SandboxPlanner(client=client)
    qa = QAEngineer(client=client, planner=planner)

    review = ReviewResult(is_approved=False, feedback="Not ready")

    builder = WorkflowBuilder(start_executor=qa)
    workflow = builder.build()

    found_output = False
    async for event in workflow.run(review, stream=True):
        if event.type != "executor_completed":
            continue

        payloads = event.data if isinstance(event.data, list) else [event.data]
        if any(isinstance(item, ReviewResult) and item.feedback == "Not ready" for item in payloads):
            found_output = True
            break

    assert found_output, "QA should forward a rejected ReviewResult without sandbox execution."
