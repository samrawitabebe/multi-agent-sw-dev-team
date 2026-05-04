import asyncio

from utils import log
from workflow import stream_sdlc_workflow


def _format_event_data(data: object) -> str:
    text = repr(data)
    if len(text) > 120:
        return text[:117] + "..."
    return text


async def run_sdlc_workflow(requirement: str, project_name: str) -> None:
    async for event in stream_sdlc_workflow(requirement, project_name):
        if event.type == "executor_invoked":
            log.info(f"▶  {event.executor_id}")
        elif event.type == "executor_completed":
            log.info(f"✓  {event.executor_id} → {_format_event_data(event.data)}")
        elif event.type == "executor_failed":
            log.error(f"✗  {event.executor_id}: {getattr(event, 'error', '')}")
        elif event.type == "warning":
            log.warning(f"⚠  {getattr(event, 'message', event)}")
        elif event.type == "error":
            log.error(f"✗  {getattr(event, 'executor_id', '')}: {getattr(event, 'error', '')}")


if __name__ == "__main__":
    REQUIREMENT = input("What do you want to build? ").strip()
    PROJECT_NAME = input("Project name (use the same name to continue an existing project): ").strip()
    asyncio.run(run_sdlc_workflow(requirement=REQUIREMENT, project_name=PROJECT_NAME))
