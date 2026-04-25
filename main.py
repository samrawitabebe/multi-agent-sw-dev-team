import asyncio

from agent_framework import Case, Default, FileCheckpointStorage, WorkflowBuilder

from agents import Developer, DevOps, End, HumanGate, ProductOwner, QAEngineer, Reviewer, SandboxPlanner
from agents.orchestration import BacklogManager
from config import CHECKPOINT_DIR, CODER_MODEL, SDLC_MODE, openai_client
from hitl import terminal_hitl_prompt
from memory import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlRequest, ReviewResult
from tracing import setup_observability, workflow_run_span
from utils import log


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


async def run_sdlc_workflow(requirement: str, project_name: str):
    setup_observability()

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
    end = End()

    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    checkpoint_storage = FileCheckpointStorage(str(CHECKPOINT_DIR))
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
            Case(condition=lambda res: isinstance(res, ReviewResult) and res.is_approved, target=qa),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        qa,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(condition=lambda res: isinstance(res, DeploymentStatus), target=manager),
            Case(condition=lambda res: isinstance(res, ReviewResult) and res.is_approved, target=devops),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        devops,
        [
            Case(condition=lambda res: isinstance(res, str), target=product_owner),
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(condition=lambda res: isinstance(res, DeploymentStatus), target=manager),
            Default(target=developer),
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
            Case(condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "QA", target=qa),
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "DevOps",
                target=devops,
            ),
            Default(target=end),
        ],
    )

    workflow = builder.build()

    log.info(f"Starting SDLC workflow for: '{requirement}' (project: '{project_name}')")

    async def process_events(stream) -> dict:
        responses = {}
        async for event in stream:
            if event.type == "executor_started":
                log.info(f"▶  {event.executor_id}")
            elif event.type == "executor_completed":
                log.info(f"✓  {event.executor_id} → {_format_event_data(event.data)}")
            elif event.type == "request_info":
                decision = await terminal_hitl_prompt(event.data)
                responses[event.request_id] = decision
            elif event.type == "error":
                log.error(f"✗  {event.executor_id}: {event.error}")
            elif event.type == "tool_call":
                log.info(f"   🔧 {event.tool_name}({_summarise_tool_args(event.arguments)})")
            elif event.type == "tool_result":
                log.info(f"   ↩  {event.tool_name}: {str(event.result)[:120]}")
        return responses

    with workflow_run_span():
        try:
            pending = await process_events(workflow.run(requirement, stream=True))
            while pending:
                pending = await process_events(workflow.run(stream=True, responses=pending))
            log.info("Workflow complete.")
        except Exception as e:
            log.error(f"Workflow failed: {e}", exc_info=True)


if __name__ == "__main__":
    REQUIREMENT = input("What do you want to build? ").strip()
    PROJECT_NAME = input("Project name (use the same name to continue an existing project): ").strip()
    asyncio.run(run_sdlc_workflow(requirement=REQUIREMENT, project_name=PROJECT_NAME))
