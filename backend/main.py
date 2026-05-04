import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable

from agent_framework import Case, Default, Executor, FileCheckpointStorage, WorkflowBuilder

from agents import Developer, DevOps, End, HumanGate, ProductOwner, QAEngineer, Reviewer, SandboxPlanner
from agents.orchestration import BacklogManager
from config import CHECKPOINT_DIR, CODER_MODEL, SDLC_MODE, openai_client, repo
from hitl import terminal_hitl_prompt
from memory import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlRequest, QAFeedback, ReviewerFeedback
from tracing import setup_observability, workflow_run_span
from utils import log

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
            Case(condition=lambda res: isinstance(res, QAFeedback) and res.is_approved, target=manager),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        devops,
        [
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
            Default(target=end),
        ],
    )

    return builder.build()


def _summarise_tool_args(args: dict) -> str:
    parts = []
    for k, v in (args or {}).items():
        s = str(v)
        parts.append(f"{k}={s[:60]!r}" if len(s) > 60 else f"{k}={s!r}")
    return ", ".join(parts)


def _format_event_data(data: object) -> str:
    text = repr(data)
    if len(text) > 120:
        return text[:117] + "..."
    return text


def _build_default_workflow(project_name: str):
    repo_name = project_name if SDLC_MODE == "integrated" else None
    if repo_name:
        log.info(f"Integrated mode — DevOps will configure '{repo_name}'.")
    else:
        log.info("Local mode — no external integrations.")

    client = openai_client()
    developer_client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=project_name)

    product_owner = ProductOwner(client=client, memory=memory)
    manager = BacklogManager()
    developer = Developer(client=developer_client, memory=memory, repo_name=repo_name)
    reviewer = Reviewer(client=client, memory=memory)
    planner = SandboxPlanner(client=client)
    qa = QAEngineer(client=client, planner=planner)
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


async def stream_sdlc_workflow(
    requirement: str,
    project_name: str,
    *,
    hitl_resolver: HitlResolver = terminal_hitl_prompt,
) -> AsyncGenerator:
    setup_observability()
    workflow = _build_default_workflow(project_name)
    log.info(f"Starting SDLC workflow for: '{requirement}' (project: '{project_name}')")

    pending: dict = {}

    async def drive(stream):
        async for event in stream:
            yield event
            if event.type == "request_info":
                pending[event.request_id] = await hitl_resolver(event.data)

    with workflow_run_span():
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


async def run_sdlc_workflow(requirement: str, project_name: str) -> None:
    async for event in stream_sdlc_workflow(requirement, project_name):
        if event.type == "executor_started":
            log.info(f"▶  {event.executor_id}")
        elif event.type == "executor_completed":
            log.info(f"✓  {event.executor_id} → {_format_event_data(event.data)}")
        elif event.type == "error":
            log.error(f"✗  {event.executor_id}: {event.error}")
        elif event.type == "tool_call":
            log.info(f"   🔧 {event.tool_name}({_summarise_tool_args(event.arguments)})")
        elif event.type == "tool_result":
            log.info(f"   ↩  {event.tool_name}: {str(event.result)[:120]}")


if __name__ == "__main__":
    REQUIREMENT = input("What do you want to build? ").strip()
    PROJECT_NAME = input("Project name (use the same name to continue an existing project): ").strip()
    asyncio.run(run_sdlc_workflow(requirement=REQUIREMENT, project_name=PROJECT_NAME))
