import pytest
from agent_framework import WorkflowBuilder

from agents.devops import DevOps
from config import openai_client
from memory import ProjectMemory


@pytest.mark.llm
@pytest.mark.asyncio
async def test_devops_forwards_goal_in_local_mode():
    client = openai_client()
    memory = ProjectMemory(project_name="test-devops")
    devops = DevOps(memory=memory, client=client)

    builder = WorkflowBuilder(start_executor=devops)
    workflow = builder.build()

    goal = "Create a simple Todo API with FastAPI"
    found_output = False
    async for event in workflow.run(goal, stream=True):
        if event.type != "executor_completed":
            continue

        payloads = event.data if isinstance(event.data, list) else [event.data]
        if any(item == goal for item in payloads):
            found_output = True
            break

    assert found_output, "DevOps should forward the goal in local mode."
