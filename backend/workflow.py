from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Literal

from agent_framework import Case, Default, Executor, FileCheckpointStorage, WorkflowBuilder

from agents import Developer, DevOps, End, HumanGate, ProductOwner, QAEngineer, Reviewer, SandboxPlanner
from agents.orchestration import BacklogManager
from config import CHECKPOINT_DIR, CODER_MODEL, SDLC_MODE, openai_client, repo
from hitl import terminal_hitl_prompt
from memory import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlRequest, QAFeedback, ReviewerFeedback
from tracing import setup_observability, workflow_run_span
from utils import log

Mode = Literal["local", "integrated"]
HitlResolver = Callable[[HitlRequest], Awaitable[HitlDecision]]


def build_sdlc_workflow(
    *,
    devops: Executor,
    product_owner: Executor,
    manager: Executor,
    developer: Executor,
    reviewer: Executor,
    qa: Executor,
    human_gate: Executor,
    end: Executor,
    checkpoint_storage: FileCheckpointStorage | None = None,
):
    builder = WorkflowBuilder(start_executor=devops, checkpoint_storage=checkpoint_storage)

    builder.add_switch_case_edge_group(
        product_owner,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Default(target=manager),
        ],
    )

    builder.add_switch_case_edge_group(
        manager,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(condition=lambda res: isinstance(res, QAFeedback), target=devops),
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus) and res.status in ("COMPLETE", "ABORTED"),
                target=end,
            ),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        developer,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(condition=lambda res: isinstance(res, DeploymentStatus), target=manager),
            Default(target=reviewer),
        ],
    )

    builder.add_switch_case_edge_group(
        reviewer,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(condition=lambda res: isinstance(res, DeploymentStatus), target=manager),
            Case(condition=lambda res: isinstance(res, ReviewerFeedback) and res.is_approved, target=qa),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        qa,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(
                condition=lambda res: (
                    isinstance(res, DeploymentStatus) or (isinstance(res, QAFeedback) and res.is_approved)
                ),
                target=manager,
            ),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        devops,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(condition=lambda res: isinstance(res, str), target=product_owner),
            Default(target=manager),
        ],
    )

    builder.add_switch_case_edge_group(
        human_gate,
        [
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "ProductOwner",
                target=product_owner,
            ),
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "Developer",
                target=developer,
            ),
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "Reviewer",
                target=reviewer,
            ),
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "BacklogManager",
                target=manager,
            ),
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "QAEngineer",
                target=qa,
            ),
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "DevOps",
                target=devops,
            ),
            Default(target=end),
        ],
    )

    return builder.build()


async def _build_default_workflow(project_name: str, mode: Mode):
    repo_name = project_name if mode == "integrated" else None
    if repo_name:
        log.info(f"Integrated mode — DevOps will configure '{repo_name}'.")
    else:
        log.info("Local mode — no external integrations.")

    client = openai_client()
    developer_client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=project_name, mode=mode)

    # Decide once per run whether this is a "new" or "existing" project.
    # New projects get the constitution embedded in agent system prompts;
    # existing projects rely on the memory provider to inject it.
    if memory.enabled:
        try:
            existing = await memory.get_project_standards()
        except Exception as e:
            log.warning(f"workflow: constitution fetch failed ({e}); treating project as new.")
            existing = None
        if existing:
            memory.has_constitution = True
        else:
            from prompts import load_project_standards

            content = load_project_standards("workflow-init", project_name).strip()
            if content:
                try:
                    await memory.save_project_standards(content)
                except Exception as e:
                    log.warning(f"workflow: constitution write failed ({e}).")
            # has_constitution stays False so agents embed in system prompt.
    # If memory is disabled, has_constitution stays False and the file-based
    # fallback in agents.base._maybe_append_constitution embeds it directly.

    product_owner = ProductOwner(client=client, memory=memory)
    manager = BacklogManager()
    developer = Developer(client=developer_client, memory=memory, repo_name=repo_name)
    reviewer = Reviewer(client=developer_client, memory=memory, repo_name=repo_name)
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


def _resolve_mode(mode: Mode | None) -> Mode:
    if mode is not None:
        return mode
    return "integrated" if SDLC_MODE == "integrated" else "local"


async def stream_sdlc_workflow(
    requirement: str,
    project_name: str,
    *,
    mode: Mode | None = None,
    session_id: str | None = None,
    on_trace: Callable[[str], None] | None = None,
    hitl_resolver: HitlResolver = terminal_hitl_prompt,
) -> AsyncGenerator:
    setup_observability()
    resolved_mode = _resolve_mode(mode)
    workflow = await _build_default_workflow(project_name, resolved_mode)
    log.info(f"Starting SDLC workflow for: '{requirement}' (project: '{project_name}')")

    pending: dict = {}

    async def drive(stream):
        async for event in stream:
            yield event
            if event.type == "request_info":
                pending[event.request_id] = await hitl_resolver(event.data)

    with workflow_run_span(session_id) as (_sid, trace_id):
        if on_trace:
            on_trace(trace_id)
        try:
            async for ev in drive(workflow.run(requirement, stream=True)):
                yield ev
            while pending:
                responses, pending_now = dict(pending), pending
                pending_now.clear()
                async for ev in drive(workflow.run(stream=True, responses=responses)):
                    yield ev
            log.info("Workflow complete.")
        except Exception as e:
            log.error(f"Workflow failed: {e}", exc_info=True)
            raise
