import uuid

import pytest
from agent_framework import WorkflowBuilder

from agents.devops import DEPLOY_OUTPUT_DIR, DevOps
from config import GITHUB_OWNER, openai_client
from memory import ProjectMemory
from models import DeploymentStatus
from tests.constants import DEFAULT_PROJECT_GOAL, DEFAULT_REPO_NAME, DEVOPS_PROJECT_NAME


@pytest.mark.llm
@pytest.mark.asyncio
async def test_devops_builds_agent_in_integrated_mode():
    client = openai_client()
    memory = ProjectMemory(project_name=DEVOPS_PROJECT_NAME)
    devops = DevOps(memory=memory, client=client)

    assert devops._agent is not None
    assert devops._agent_name() == "DevOpsAgent"
    assert isinstance(devops._instructions(), str)


@pytest.mark.llm
# @pytest.mark.skip(
#     "Comment out this line to run the test against the real GitHub API. "
#     "Requires GITHUB_TOKEN env var with repo creation permissions."
# )
@pytest.mark.asyncio
async def test_devops_creates_repo_and_ci_via_mcp():
    from tools.mcp_tools import github_mcp_tool

    repo_name = f"devops-llm-test-{uuid.uuid4().hex[:8]}"
    memory = ProjectMemory(project_name=f"devops-llm-{repo_name}")
    devops = DevOps(memory=memory, client=openai_client(), repo_name=repo_name)

    builder = WorkflowBuilder(start_executor=devops)
    workflow = builder.build()

    output = None
    async for event in workflow.run(DEFAULT_PROJECT_GOAL, stream=True):
        if event.type == "executor_completed":
            output = event.output

    assert output is not None

    async with github_mcp_tool("devops") as tool:
        branches = await tool.call_tool("list_branches", owner=GITHUB_OWNER, repo=repo_name)
        assert branches, f"Expected at least one branch in {GITHUB_OWNER}/{repo_name}"

        try:
            ci_file = await tool.call_tool(
                "get_file_contents",
                owner=GITHUB_OWNER,
                repo=repo_name,
                path=".github/workflows/ci.yml",
                ref="main",
            )
        except Exception as ex:
            message = str(ex)
            if "missing required parameter: path" in message or "failed to resolve git reference" in message:
                ci_file = await tool.call_tool(
                    "search_code",
                    query=f"repo:{GITHUB_OWNER}/{repo_name} path:.github/workflows filename:ci.yml",
                    perPage=10,
                )
            else:
                raise

        assert ci_file, f"Expected CI workflow at .github/workflows/ci.yml in {repo_name}"


@pytest.mark.llm
# @pytest.mark.skip(
#     "Comment out this line to run the deploy test against the real GitHub API. "
#     "Requires GITHUB_TOKEN, an existing test repo with .github/workflows/deploy.yml "
#     "and a buildable Dockerfile, and runs for 1–3 minutes while GitHub Actions builds the image."
# )
@pytest.mark.asyncio
async def test_devops_deploys_image_via_mcp():
    """Trigger the deploy workflow on the test repo, poll until the build
    finishes, and confirm the docker-image artifact landed in ./deploy/.
    No LLM in this path — pure MCP-driven Python."""
    repo_name = DEFAULT_REPO_NAME
    memory = ProjectMemory(project_name=DEVOPS_PROJECT_NAME)
    devops = DevOps(memory=memory, client=openai_client(), repo_name=repo_name)

    # Clear any prior local artifact so a stale file can't make the test pass.
    expected_tar = DEPLOY_OUTPUT_DIR / f"{repo_name}.tar"
    if expected_tar.exists():
        expected_tar.unlink()

    status = await devops._deploy_integrated()

    assert isinstance(status, DeploymentStatus)
    assert status.status == "SUCCESS", f"Deploy failed: {status.details}"
    assert status.environment == "local"
    assert expected_tar.exists(), f"Image tar not found at {expected_tar} after deploy."
    assert expected_tar.stat().st_size > 0, f"Image tar at {expected_tar} is empty."

    # Sanity: the tar should be a real Docker image (starts with the OCI/v1 manifest tar header).
    head = expected_tar.read_bytes()[:512]
    assert b"manifest.json" in head or expected_tar.stat().st_size > 1024, (
        "Downloaded file does not look like a docker save tar."
    )
