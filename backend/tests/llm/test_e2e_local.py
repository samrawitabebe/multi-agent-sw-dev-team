"""End-to-end LLM tests for local mode.

    poetry run pytest -m llm tests/llm/test_e2e_local.py -v -s

Requires:
- `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL_NAME` env vars
- Docker daemon running (the QA sandbox needs it)
"""

import shutil
import uuid
from pathlib import Path

import pytest
from agent_framework import FileCheckpointStorage

from agents import Developer, DevOps, End, HumanGate, ProductOwner, QAEngineer, Reviewer, SandboxPlanner
from agents.orchestration import BacklogManager
from config import CHECKPOINT_DIR, CODER_MODEL, openai_client, repo
from memory import ProjectMemory
from sandbox.executor import _docker_available
from tests.llm._e2e_drive import drive_workflow
from workflow import build_sdlc_workflow


@pytest.fixture
def isolated_repo_main():
    """Back up `repo/main/` before the test and restore it afterwards.

    The reviewer commits straight to `repo/main/` in local mode, so without
    isolation an E2E test would pollute the project's deployment state.
    """
    main: Path = repo.main
    backup: Path | None = None
    if main.exists() and any(main.iterdir()):
        backup = main.parent / f".main.bak.{uuid.uuid4().hex[:8]}"
        shutil.move(str(main), str(backup))
        main.mkdir(parents=True, exist_ok=True)

    try:
        yield main
    finally:
        if backup is not None:
            if main.exists():
                shutil.rmtree(main, ignore_errors=True)
            shutil.move(str(backup), str(main))


def _build_local_workflow(project_name: str):
    client = openai_client()
    coder_client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=project_name)

    product_owner = ProductOwner(client=client, memory=memory)
    manager = BacklogManager()
    developer = Developer(client=coder_client, memory=memory)  # no repo_name → local mode
    reviewer = Reviewer(client=client, memory=memory)
    planner = SandboxPlanner(client=client)
    qa = QAEngineer(client=client, planner=planner)  # no repo_name → local mode
    devops = DevOps(memory=memory, client=client)  # no repo_name → local mode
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


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.llm
@pytest.mark.asyncio
async def test_e2e_local_t1_greeting_api(isolated_repo_main: Path) -> None:
    if not await _docker_available():
        pytest.skip("Docker is required for the QA sandbox phase.")

    project_name = f"e2e-t1-greeting-{uuid.uuid4().hex[:8]}"
    goal = "Create a FastAPI service exposing a single GET /hello endpoint that returns a JSON greeting."

    workflow = _build_local_workflow(project_name)
    stats = await drive_workflow(workflow, kickoff_goal=goal)

    # Liveness assertions — the workflow must terminate cleanly.
    assert not stats.aborted, f"Workflow aborted unexpectedly. Errors: {stats.errors}"
    assert stats.successful_deploys >= 1, (
        f"Expected at least one SUCCESS deployment; got "
        f"{stats.successful_deploys} success / {stats.failed_deploys} failed / "
        f"{stats.skipped_stories} skipped. HITL: {stats.hitl_choices}. "
        f"Errors: {stats.errors}"
    )

    # Outcome assertions — the deployed artifact must look right.
    main_tree = repo.read_main_tree()
    assert main_tree, "repo/main/ is empty after deployment."

    all_code = "\n".join(main_tree.values())
    has_fastapi = "FastAPI" in all_code or "fastapi" in all_code
    has_hello = "/hello" in all_code
    assert has_fastapi, f"Deployed code does not import or use FastAPI. Files: {sorted(main_tree.keys())}"
    assert has_hello, f"Deployed code does not expose /hello. Files: {sorted(main_tree.keys())}"


@pytest.mark.llm
@pytest.mark.asyncio
async def test_e2e_local_t3_todo_api(isolated_repo_main: Path) -> None:
    if not await _docker_available():
        pytest.skip("Docker is required for the QA sandbox phase.")

    project_name = f"e2e-t3-todo-{uuid.uuid4().hex[:8]}"
    goal = "Create a simple Todo API with FastAPI. Support create, list, get, update, and delete."

    workflow = _build_local_workflow(project_name)
    stats = await drive_workflow(workflow, kickoff_goal=goal)

    assert not stats.aborted, f"Workflow aborted unexpectedly. Errors: {stats.errors}"
    assert stats.successful_deploys >= 1, (
        f"Expected at least one SUCCESS deployment; got "
        f"{stats.successful_deploys} success / {stats.failed_deploys} failed / "
        f"{stats.skipped_stories} skipped. HITL: {stats.hitl_choices}. "
        f"Errors: {stats.errors}"
    )

    main_tree = repo.read_main_tree()
    assert main_tree, "repo/main/ is empty after deployment."

    all_code = "\n".join(main_tree.values())
    assert "FastAPI" in all_code or "fastapi" in all_code, (
        f"Deployed code is not a FastAPI app. Files: {sorted(main_tree.keys())}"
    )
    assert any("todo" in fname.lower() or "todos" in code.lower() for fname, code in main_tree.items()), (
        f"Deployed code has no todos resource. Files: {sorted(main_tree.keys())}"
    )
