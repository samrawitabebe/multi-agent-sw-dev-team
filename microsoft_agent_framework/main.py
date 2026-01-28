# main.py
import asyncio
from config import get_client
from .agents import ProductOwner, BacklogManager, Developer
from agent_framework import (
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

    builder = WorkflowBuilder()

    builder.set_start_executor(po)
    builder.add_edge(po, manager)
    builder.add_edge(manager, dev)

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
