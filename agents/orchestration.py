from agent_framework import Executor, handler, WorkflowContext
from utils import (
    CURRENT_STORY,
    PENDING_STORIES,
)
from models import Backlog, UserStory, DeploymentStatus


class BacklogManager(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "BacklogManager")

    @handler
    async def process_next(
        self,
        incoming: Backlog | DeploymentStatus,
        ctx: WorkflowContext[UserStory | DeploymentStatus],
    ) -> None:
        """
        Manages the user story loop:
        1. Receives a Backlog (start) OR a DeploymentStatus (end of one cycle).
        2. Pops the next story.
        3. Routes it to the Developer.
        """

        try:
            pending_data = ctx.get_state(PENDING_STORIES)
            stories = [UserStory(**s) for s in pending_data] if pending_data else []
            print(f"[BacklogManager]: Found {len(stories)} pending stories in state.")
        except KeyError:
            stories = []

        if isinstance(incoming, Backlog):
            print(
                f"[BacklogManager]: Project '{incoming.project_name}' received. {len(incoming.stories)} stories found."
            )
            stories = incoming.stories

        if not stories:
            print("[BacklogManager]: No more stories in backlog.")
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="COMPLETE",
                    details="The project has been successfully finalized.",
                )
            )
            return

        current_story = stories.pop(0)

        ctx.set_state(CURRENT_STORY, current_story.model_dump())
        ctx.set_state(PENDING_STORIES, [s.model_dump() for s in stories])

        print(f"[BacklogManager]: Starting work on: {current_story.title}")

        await ctx.send_message(current_story)


class End(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "end")

    @handler
    async def finalize(self, data: DeploymentStatus, ctx: WorkflowContext) -> None:
        print("[End]: Project completed successfully!")
