from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from agent_framework import WorkflowBuilder

from agents.devops import DevOps
from memory import ProjectMemory
from tests.constants import (
    DEFAULT_PROJECT_GOAL,
    DEVOPS_INTEGRATED_PROJECT_NAME,
    DEVOPS_PROJECT_NAME,
    DEVOPS_REPO_NAME,
)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_devops_forwards_goal_in_local_mode():
    memory = ProjectMemory(project_name=DEVOPS_PROJECT_NAME)
    devops = DevOps(memory=memory, client=None)

    builder = WorkflowBuilder(start_executor=devops)
    workflow = builder.build()

    goal = DEFAULT_PROJECT_GOAL
    found_output = False
    async for event in workflow.run(goal, stream=True):
        if event.type != "executor_completed":
            continue

        payloads = event.data if isinstance(event.data, list) else [event.data]
        if any(item == goal for item in payloads):
            found_output = True
            break

    assert found_output, "DevOps should forward the goal in local mode."


@pytest.mark.integration
@pytest.mark.asyncio
async def test_devops_configures_repo_in_integrated_mode():
    memory = ProjectMemory(project_name=DEVOPS_INTEGRATED_PROJECT_NAME)

    with patch("tools.mcp_tools.github_mcp_tool", return_value=MagicMock(name="github_devops_tool")):
        devops = DevOps(memory=memory, client=None, repo_name=DEVOPS_REPO_NAME)

    mock_agent = MagicMock()
    mock_agent.run = AsyncMock(return_value=MagicMock(value="Configuration complete"))
    mock_agent.__aenter__ = AsyncMock(return_value=mock_agent)
    mock_agent.__aexit__ = AsyncMock(return_value=False)
    devops._agent = mock_agent

    builder = WorkflowBuilder(start_executor=devops)
    workflow = builder.build()

    found_completion = False
    async for event in workflow.run(DEFAULT_PROJECT_GOAL, stream=True):
        if event.type == "executor_completed":
            found_completion = True
            break

    assert found_completion, "DevOps should complete configuration in integrated mode."
    mock_agent.run.assert_called_once()
