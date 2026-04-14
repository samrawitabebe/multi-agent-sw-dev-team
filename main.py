import asyncio
from config import openai_coder_client, openai_chat_client, setup_observability
from models import DeploymentStatus
from agents.orchestration import BacklogManager, End
from agents.devops import DevOps
from agents.product_owner import ProductOwner
from agents.reviewer import Reviewer
from agents.qa import QAEngineer
from agents.developer import Developer
from agent_framework import Case, Default, WorkflowBuilder
from memory import ProjectMemory
from utils import log


async def run_sdlc_workflow(requirement: str, project_name: str):
    setup_observability()
    client = openai_chat_client()
    developer_client = openai_coder_client()

    # Memory is scoped to the user-provided project name
    memory = ProjectMemory(project_name=project_name)

    product_owner = ProductOwner(client=client, memory=memory)
    manager = BacklogManager()
    developer = Developer(client=developer_client, memory=memory)
    reviewer = Reviewer(client=client, memory=memory)
    qa = QAEngineer(client=client)
    devops = DevOps(memory=memory)
    end = End()

    builder = WorkflowBuilder(start_executor=product_owner)

    builder.add_edge(product_owner, manager)

    builder.add_switch_case_edge_group(
        manager,
        [
            Case(
                condition=lambda res: (
                    isinstance(res, DeploymentStatus)
                    and res.status in ("COMPLETE", "ABORTED")
                ),
                target=end,
            ),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        developer,
        [
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus),
                target=manager,
            ),
            Default(target=reviewer),
        ],
    )

    builder.add_switch_case_edge_group(
        reviewer,
        [
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus),
                target=manager,
            ),
            Case(condition=lambda res: res.is_approved is True, target=qa),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        qa,
        [
            Case(condition=lambda res: res.is_approved is True, target=devops),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        devops,
        [
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus),
                target=manager,
            ),
            Default(target=developer),  # ReviewResult(rejected) goes back to developer
        ],
    )

    workflow = builder.build()

    log.info(f"Starting SDLC workflow for: '{requirement}' (project: '{project_name}')")

    try:
        async for event in workflow.run(requirement, stream=True):
            if event.type == "executor_started":
                log.info(f"▶  {event.executor_id}")
            elif event.type == "executor_completed":
                log.info(f"✓  {event.executor_id} → {type(event.output).__name__}")
            elif event.type == "error":
                log.error(f"✗  {event.executor_id}: {event.error}")

        log.info("Workflow complete.")

    except Exception as e:
        log.error(f"Workflow failed: {e}", exc_info=True)


if __name__ == "__main__":
    REQUIREMENT = "Create a simple Todo API with FastAPI"
    PROJECT_NAME = "todo-api-fastapi"

    asyncio.run(run_sdlc_workflow(requirement=REQUIREMENT, project_name=PROJECT_NAME))
