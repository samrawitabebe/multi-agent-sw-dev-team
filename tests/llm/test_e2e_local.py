"""End-to-end LLM tests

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
from main import build_sdlc_workflow
from memory import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlRequest
from sandbox.executor import _docker_available

# ---------------------------------------------------------------------------
# Auto-HITL policy
# ---------------------------------------------------------------------------
#
# These tests run unattended, so every HITL gate must be resolved
# automatically. The policy below picks the first option matching the
# agent's preferred label, falling back to a general priority list.
# The intent is to keep the workflow moving forward without ever choosing
# Abort — Abort would short-circuit the test and hide real bugs upstream.
# Skip is acceptable as a last resort; it terminates a story but lets the
# rest of the backlog continue.
# ---------------------------------------------------------------------------

_PREFERRED_LABELS_BY_AGENT: dict[str, list[str]] = {
    "ProductOwner": ["Proceed"],  # accept whatever backlog the PO produced
    "Developer": ["Skip"],  # if the developer maxed out attempts, drop the story
    # OVERRIDE rather than TRUST_REVIEWER: in unattended runs the right
    # default is to let the (possibly imperfect) code through to QA, where
    # the sandbox is the actual arbiter of correctness. TRUST_REVIEWER
    # deterministically wastes one revision attempt on a non-actionable
    # round-trip and then triggers max-revisions skip, useful in
    # production but a dead end for an automated smoke test.
    "Reviewer": ["Override"],
    "QA": ["Reject"],  # be strict on smoke ambiguity
    "DevOps": ["Deploy"],  # auto-merge approved stories
}

_FALLBACK_LABEL_PRIORITY: list[str] = [
    "Proceed",
    "Deploy",
    "Override",
    "Trust reviewer",
    "Skip",
    "Reject",
    "Retry",
]


def _auto_decide(request: HitlRequest) -> HitlDecision:
    """Pick a sensible HITL option without any human input.

    Order of preference:
      1. The agent-specific label list above.
      2. The general fallback priority list.
      3. The first non-Abort option (sanity fallback so the workflow
         never gets stuck if a future agent introduces unexpected labels).
    """
    labels = [opt.label for opt in request.options]

    candidates = _PREFERRED_LABELS_BY_AGENT.get(request.agent, []) + _FALLBACK_LABEL_PRIORITY
    for label in candidates:
        if label in labels:
            choice = labels.index(label) + 1
            return HitlDecision(
                return_to=request.return_to,
                agent=request.agent,
                reason=request.reason,
                choice=choice,
                label=label,
            )

    # Last resort: first non-Abort option, so we never end the test through
    # the auto-responder.
    for i, opt in enumerate(request.options):
        if opt.label != "Abort":
            return HitlDecision(
                return_to=request.return_to,
                agent=request.agent,
                reason=request.reason,
                choice=i + 1,
                label=opt.label,
            )

    raise RuntimeError(f"_auto_decide: every option is Abort for {request.agent}: {labels!r}")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_repo_main():
    """Back up `repo/main/` before the test and restore it afterwards.

    The local DevOps path commits straight to `repo/main/`, so without
    isolation an E2E test would pollute the project's deployment state.
    This fixture moves the existing main aside, gives the test a clean
    slate, then swaps the original back into place.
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


# ---------------------------------------------------------------------------
# Event-loop helper
# ---------------------------------------------------------------------------


class _RunStats:
    """Lightweight aggregate of what the workflow emitted during a run."""

    def __init__(self) -> None:
        self.successful_deploys = 0
        self.failed_deploys = 0
        self.skipped_stories = 0
        self.aborted = False
        self.hitl_choices: list[tuple[str, str]] = []  # (agent, label)
        self.errors: list[str] = []


async def _drive_workflow(workflow, kickoff_goal: str) -> _RunStats:
    """Run the workflow to completion, auto-resolving HITL requests.

    Mirrors `main.run_sdlc_workflow`'s event loop but replaces the terminal
    HITL prompt with `_auto_decide` and aggregates outcome statistics
    instead of just logging them.
    """
    stats = _RunStats()

    async def _process(stream) -> dict:
        responses: dict = {}
        async for event in stream:
            if event.type == "executor_completed":
                payloads = event.data if isinstance(event.data, list) else [event.data]
                for p in payloads:
                    if isinstance(p, DeploymentStatus):
                        if p.status == "SUCCESS":
                            stats.successful_deploys += 1
                        elif p.status == "FAILED":
                            stats.failed_deploys += 1
                        elif p.status == "SKIPPED":
                            stats.skipped_stories += 1
                        elif p.status == "ABORTED":
                            stats.aborted = True
            elif event.type == "request_info":
                decision = _auto_decide(event.data)
                stats.hitl_choices.append((event.data.agent, decision.label))
                print(f"  [auto-HITL] {event.data.agent} → {decision.label}")
                responses[event.request_id] = decision
            elif event.type == "error":
                msg = f"{event.executor_id}: {event.error}"
                stats.errors.append(msg)
                print(f"  [error] {msg}")
        return responses

    pending = await _process(workflow.run(kickoff_goal, stream=True))
    while pending:
        pending = await _process(workflow.run(stream=True, responses=pending))

    return stats


# ---------------------------------------------------------------------------
# Workflow factory
# ---------------------------------------------------------------------------


def _build_local_workflow(project_name: str):
    """Construct the production workflow with all agents in local mode."""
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
    end = End()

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
    stats = await _drive_workflow(workflow, kickoff_goal=goal)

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
    stats = await _drive_workflow(workflow, kickoff_goal=goal)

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
