import pytest
from agent_framework import WorkflowBuilder

from agents.developer import Developer
from config import CODER_MODEL, GITHUB_OWNER, openai_client
from memory import ProjectMemory
from models import CodeIncrement, UserStory
from tests.constants import DEFAULT_REPO_NAME, DEVELOPER_PROJECT_NAME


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


@pytest.mark.llm
# @pytest.mark.skip(
#     "Comment out this line to run the test against the real GitHub API. "
#     "Requires GITHUB_TOKEN env var with repo creation permissions."
# )
@pytest.mark.asyncio
async def test_developer_creates_pr_via_mcp():
    from tools.mcp_tools import github_mcp_tool

    repo_name = DEFAULT_REPO_NAME
    client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=DEVELOPER_PROJECT_NAME)
    developer = Developer(client=client, memory=memory, repo_name=repo_name)

    story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["GET /ping returns 200", "Response body is {'status': 'ok'}"],
        issue_number=1,
    )

    builder = WorkflowBuilder(start_executor=developer)
    workflow = builder.build()

    artifact: CodeIncrement | None = None
    async for event in workflow.run(story, stream=True):
        if event.type == "tool_call":
            print(f"🔧 {event.tool_name}({event.arguments})")
        elif event.type == "tool_result":
            print(f"↩  {event.tool_name}: {str(event.result)[:200]}")
        elif event.type == "executor_completed":
            payloads = event.data if isinstance(event.data, list) else [event.data]
            for item in payloads:
                if isinstance(item, CodeIncrement):
                    artifact = item
                    break

    assert artifact is not None, "Developer should have produced a CodeIncrement."
    assert artifact.pr_number is not None, "Integrated mode must produce a PR number."
    assert artifact.branch is not None, "Integrated mode must produce a branch name."

    async with github_mcp_tool("developer") as tool:
        pr = await tool.call_tool(
            "pull_request_read",
            method="get",
            owner=GITHUB_OWNER,
            repo=repo_name,
            pullNumber=artifact.pr_number,
        )
        assert pr, f"Expected PR #{artifact.pr_number} to exist in {GITHUB_OWNER}/{repo_name}"

        files = await tool.call_tool(
            "pull_request_read",
            method="get_files",
            owner=GITHUB_OWNER,
            repo=repo_name,
            pullNumber=artifact.pr_number,
        )
        assert files, f"Expected PR #{artifact.pr_number} to contain changed files"
