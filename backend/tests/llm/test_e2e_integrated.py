"""End-to-end LLM smoke test for integrated (GitHub) mode.

    poetry run pytest -m llm tests/llm/test_e2e_integrated.py -v -s

Validates the full integrated pipeline against a real, freshly-created
GitHub repository:

- DevOps configures the repo (Dockerfile, ci.yml, deploy.yml, etc.) via MCP.
- Developer creates a branch, pushes files, and opens a PR via MCP.
- Reviewer fetches the PR, posts a review, and merges via MCP.
- QA clones the merged main and runs the local Docker sandbox.
- DevOps triggers deploy.yml on Actions, polls for completion, and downloads
  the docker-image artifact.
- End writes the deployment report alongside the tar.

Slow: typically several minutes. Costs LLM tokens and creates a real GitHub
repo (not auto-deleted).

Requires:
- `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL_NAME` env vars
- `GITHUB_TOKEN` with permission to create repositories under `GITHUB_OWNER`
- Docker daemon running (the QA sandbox needs it)
"""

import uuid

import pytest
from agent_framework import FileCheckpointStorage

from agents import Developer, DevOps, End, HumanGate, ProductOwner, QAEngineer, Reviewer, SandboxPlanner
from agents.devops import DEPLOY_OUTPUT_DIR
from agents.orchestration import BacklogManager
from config import CHECKPOINT_DIR, CODER_MODEL, GITHUB_TOKEN, openai_client, repo
from memory import ProjectMemory
from sandbox.executor import _docker_available
from tests.llm._e2e_drive import drive_workflow
from utils.text import slug
from workflow import build_sdlc_workflow


def _build_integrated_workflow(project_name: str, repo_name: str):
    client = openai_client()
    coder_client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=project_name)

    product_owner = ProductOwner(client=client, memory=memory)
    manager = BacklogManager()
    developer = Developer(client=coder_client, memory=memory, repo_name=repo_name)
    reviewer = Reviewer(client=client, memory=memory, repo_name=repo_name)
    planner = SandboxPlanner(client=client)
    qa = QAEngineer(client=client, planner=planner, repo_name=repo_name)
    devops = DevOps(memory=memory, client=client, repo_name=repo_name)
    human_gate = HumanGate()
    end = End(project_name=project_name, repo=repo)

    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    checkpoint_storage = FileCheckpointStorage(str(CHECKPOINT_DIR))

    return build_sdlc_workflow(
        devops=devops,
        product_owner=product_owner,
        manager=manager,
        developer=developer,
        reviewer=reviewer,
        qa=qa,
        human_gate=human_gate,
        end=end,
        checkpoint_storage=checkpoint_storage,
    )


def _assert_skips_and_deploys(stats) -> None:
    assert not stats.aborted, f"Workflow aborted unexpectedly. Errors: {stats.errors}"
    assert stats.successful_deploys >= 1, (
        f"Expected at least one SUCCESS deployment; got "
        f"{stats.successful_deploys} success / {stats.failed_deploys} failed / "
        f"{stats.skipped_stories} skipped. HITL: {stats.hitl_choices}. "
        f"Errors: {stats.errors}"
    )


def _assert_artifacts_present(project_name: str) -> None:
    project_slug = slug(project_name)
    expected_tar = DEPLOY_OUTPUT_DIR / f"{project_slug}.tar"
    expected_report = DEPLOY_OUTPUT_DIR / f"{project_slug}-REPORT.md"
    assert expected_tar.exists(), f"Deploy artifact not found at {expected_tar}."
    assert expected_tar.stat().st_size > 0, f"Deploy artifact at {expected_tar} is empty."
    assert expected_report.exists(), f"Deployment report not found at {expected_report}."


@pytest.mark.llm
@pytest.mark.asyncio
async def test_e2e_integrated_t1_greeting_api() -> None:
    if not GITHUB_TOKEN:
        pytest.skip("GITHUB_TOKEN is required for integrated-mode tests.")
    if not await _docker_available():
        pytest.skip("Docker is required for the QA sandbox phase.")

    suffix = uuid.uuid4().hex[:8]
    project_name = f"e2e-integrated-t1-{suffix}"
    repo_name = f"sdlc-e2e-t1-{suffix}"
    goal = "Create a FastAPI service exposing a single GET /hello endpoint that returns a JSON greeting."

    workflow = _build_integrated_workflow(project_name=project_name, repo_name=repo_name)
    stats = await drive_workflow(workflow, kickoff_goal=goal)

    _assert_skips_and_deploys(stats)
    _assert_artifacts_present(project_name)


@pytest.mark.llm
@pytest.mark.asyncio
async def test_e2e_integrated_t3_todo_api() -> None:
    """Multi-story integrated run on a Todo CRUD goal. Exercises the full
    pipeline across several stories: dev pushes PRs, CI runs per-PR, reviewer
    waits for green CI before merging, QA tests merged main per story, and
    DevOps deploys the final image. At least one story must end in a
    successful deployment for the test to pass."""
    if not GITHUB_TOKEN:
        pytest.skip("GITHUB_TOKEN is required for integrated-mode tests.")
    if not await _docker_available():
        pytest.skip("Docker is required for the QA sandbox phase.")

    suffix = uuid.uuid4().hex[:8]
    project_name = f"e2e-integrated-t3-todo-{suffix}"
    repo_name = f"sdlc-e2e-t3-{suffix}"
    goal = "Create a simple Todo API with FastAPI. Support create, list, get, update, and delete."

    workflow = _build_integrated_workflow(project_name=project_name, repo_name=repo_name)
    stats = await drive_workflow(workflow, kickoff_goal=goal)

    _assert_skips_and_deploys(stats)
    _assert_artifacts_present(project_name)
