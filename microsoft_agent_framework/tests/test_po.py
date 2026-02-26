import pytest
from ..agents import ProductOwner
from config import openai_chat_client
from models import Backlog
from agent_framework import WorkflowBuilder


@pytest.mark.asyncio
async def test_po_backlog_generation():
    client = openai_chat_client()
    product_owner = ProductOwner(client=client)

    builder = WorkflowBuilder(start_executor=product_owner)
    workflow = builder.build()

    print("\nTesting PO agent Backlog Generation")

    found_backlog = False
    stream = workflow.run("Create a simple Todo API with FastAPI", stream=True)

    async for event in stream:
        if hasattr(event, "data") and event.data:
            if isinstance(event.data, list):
                for item in event.data:
                    if isinstance(item, Backlog):
                        assert len(item.stories) >= 1
                        assert item.project_name is not None
                        print(
                            f"[Test Passed]: PO generated project '{item.project_name}' "
                            f"with {len(item.stories)} stories."
                        )
                        found_backlog = True

    assert found_backlog, "Product Owner failed to generate a valid Backlog."
