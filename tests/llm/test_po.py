import pytest
from agent_framework import WorkflowBuilder, WorkflowEvent

from agents.human_gate import HitlRequest
from agents.product_owner import ProductOwner
from config import openai_client
from memory import ProjectMemory
from models import Backlog
from tests.constants import DEFAULT_PROJECT_GOAL, PRODUCT_OWNER_PROJECT_NAME


@pytest.mark.llm
@pytest.mark.asyncio
async def test_po_backlog_generation():
    client = openai_client()
    memory = ProjectMemory(project_name=PRODUCT_OWNER_PROJECT_NAME)
    product_owner = ProductOwner(client=client, memory=memory)

    builder = WorkflowBuilder(start_executor=product_owner)
    workflow = builder.build()

    found_output = False
    async for event in workflow.run(DEFAULT_PROJECT_GOAL, stream=True):
        if event.type == "executor_completed" and isinstance(event, WorkflowEvent):
            payloads = event.data if isinstance(event.data, list) else [event.data]
            if any(isinstance(item, (Backlog, HitlRequest)) for item in payloads):
                found_output = True
                break

    assert found_output, "ProductOwner did not emit Backlog or HitlRequest."
