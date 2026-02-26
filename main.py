import asyncio
from config import openai_coder_client, openai_chat_client, setup_observability
from models import DeploymentStatus
from agents.orchestration import (
    BacklogManager,
    End,
)
from agents.devops import DevOps
from agents.product_owner import ProductOwner
from agents.reviewer import Reviewer
from agents.qa import QAEngineer
from agents.developer import Developer
from agent_framework import Case, Default, WorkflowBuilder
from utils import log


async def run_sdlc_workflow():
    setup_observability()
    client = openai_chat_client()
    developer_client = openai_coder_client()

    product_owner = ProductOwner(client=client)
    manager = BacklogManager()
    developer = Developer(client=developer_client)
    reviewer = Reviewer(client=client)
    qa = QAEngineer(client=client)
    devops = DevOps()
    end = End()

    builder = WorkflowBuilder(start_executor=product_owner)
    builder.add_edge(product_owner, manager)
    builder.add_switch_case_edge_group(
        manager,
        [
            Case(
                condition=lambda res: (
                    isinstance(res, DeploymentStatus) and res.status == "COMPLETE"
                ),
                target=end,
            ),
            Default(target=developer),
        ],
    )
    builder.add_edge(developer, reviewer)
    builder.add_switch_case_edge_group(
        reviewer,
        [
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
    builder.add_edge(devops, manager)

    workflow = builder.build()

    log.info("Starting Software Development Lifecycle Workflow")
    requirement = "Create a simple Todo API with FastAPI"

    try:
        result = await workflow.run(requirement)
        log.info("Workflow Finished Successfully.")
        log.info(f"Final Result: {result}")

    except Exception as e:
        log.error(f"Workflow failed with error: {e}")


if __name__ == "__main__":
    asyncio.run(run_sdlc_workflow())
