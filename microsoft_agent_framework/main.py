import asyncio
from config import get_client
from models import DeploymentStatus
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

    builder = WorkflowBuilder()
    builder.register_executor(lambda: ProductOwner(client=client), name="ProductOwner")
    builder.register_executor(lambda: BacklogManager(), name="BacklogManager")
    builder.register_executor(lambda: Developer(client=client), name="Developer")
    builder.register_executor(lambda: Reviewer(client=client), name="Reviewer")
    builder.register_executor(lambda: QAEngineer(client=client), name="QAEngineer")
    builder.register_executor(lambda: DevOps(), name="DevOps")
    builder.register_executor(lambda: End(), name="End")

    builder.set_start_executor("ProductOwner")
    builder.add_edge("ProductOwner", "BacklogManager")

    builder.add_switch_case_edge_group(
        "BacklogManager",
        [
            Case(
                condition=lambda res: (
                    isinstance(res, DeploymentStatus) and res.status == "COMPLETE"
                ),
                target="End",
            ),
            Default(target="Developer"),
        ],
    )

    builder.add_edge("Developer", "Reviewer")

    builder.add_switch_case_edge_group(
        "Reviewer",
        [
            Case(condition=lambda res: res.is_approved is True, target="QAEngineer"),
            Default(target="Developer"),
        ],
    )

    builder.add_switch_case_edge_group(
        "QAEngineer",
        [
            Case(condition=lambda res: res.is_approved is True, target="DevOps"),
            Default(target="Developer"),
        ],
    )

    builder.add_edge("DevOps", "BacklogManager")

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
