import asyncio
from config import get_client
from models import DeploymentStatus, UserStory
from .agents import (
    ProductOwner,
    BacklogManager,
    Developer,
    QAEngineer,
    Reviewer,
    DevOps,
    End,
)
from agent_framework import (
    Case,
    Default,
    ExecutorCompletedEvent,
    ExecutorInvokedEvent,
    WorkflowBuilder,
    WorkflowOutputEvent,
    WorkflowFailedEvent,
    WorkflowStartedEvent,
)


async def run_sdlc_workflow():
    client = get_client()

    po = ProductOwner(client=client)
    manager = BacklogManager()
    dev = Developer(client=client)
    reviewer = Reviewer(client=client)
    qa = QAEngineer(client=client)
    devops = DevOps()
    end = End()

    builder = WorkflowBuilder()

    builder.set_start_executor(po)
    builder.add_edge(po, manager)

    builder.add_switch_case_edge_group(
        manager,
        [
            Case(
                condition=lambda res: (
                    isinstance(res, DeploymentStatus) and res.status == "COMPLETE"
                ),
                target=end,
            ),
            Case(condition=lambda res: isinstance(res, UserStory), target=dev),
        ],
    )

    builder.add_edge(dev, reviewer)
    builder.add_switch_case_edge_group(
        reviewer,
        [
            Case(condition=lambda res: res.is_approved is True, target=qa),
            Default(target=dev),
        ],
    )
    builder.add_switch_case_edge_group(
        qa,
        [
            Case(condition=lambda res: res.is_approved is True, target=devops),
            Default(target=dev),
        ],
    )

    builder.add_edge(devops, manager)

    workflow = builder.build()

    print("\nStarting Software Development Lifecycle Workflow")
    requirement = "Create a simple Todo API with FastAPI"

    async for event in workflow.run_stream(requirement):
        match event:
            case WorkflowStartedEvent():
                print("[Started]: Execution Started")

            case ExecutorInvokedEvent():
                print(f"[INVOKED]: {event.executor_id}")

            case ExecutorCompletedEvent():
                print(f"[COMPLETED]: {event.executor_id}")
                if event.data is not None:
                    for message in event.data:
                        print(message)

            case WorkflowOutputEvent():
                print(f"[OUTPUT]: {event.data}")

            case WorkflowFailedEvent():
                print(f"[ERROR]: {event.data}")


if __name__ == "__main__":
    asyncio.run(run_sdlc_workflow())
