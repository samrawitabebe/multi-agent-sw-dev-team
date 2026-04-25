import pytest
from agent_framework import WorkflowBuilder

from agents.product_owner import ProductOwner
from config import openai_client
from memory import ProjectMemory
from models import Backlog


@pytest.mark.asyncio
async def test_po_backlog_generation():
    client = openai_client()
    memory = ProjectMemory(project_name="test-po")
    product_owner = ProductOwner(client=client, memory=memory)

    builder = WorkflowBuilder(start_executor=product_owner)
    workflow = builder.build()

    found_backlog = False
    async for event in workflow.run("Create a simple Todo API with FastAPI", stream=True):
        if event.type == "executor_completed" and isinstance(event.output, Backlog):
            assert len(event.output.stories) >= 1
            found_backlog = True

    assert found_backlog, "Product Owner failed to generate a valid Backlog."
