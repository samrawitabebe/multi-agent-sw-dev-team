from agent_framework import Executor, handler, WorkflowContext
from models import Backlog, UserStory, DeploymentStatus


class BacklogManager(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "BacklogManager")

    @handler
    async def process_next(
        self, incoming: Backlog | DeploymentStatus, ctx: WorkflowContext
    ) -> None:
        """
        Manages the user story loop:
        1. Receives a Backlog (start) OR a DeploymentStatus (end of one cycle).
        2. Pops the next story.
        3. Routes it to the Developer.
        """

        try:
            pending_data = await ctx.get_shared_state("pending_stories")
            stories = [UserStory(**s) for s in pending_data] if pending_data else []
        except KeyError:
            stories = []

        if isinstance(incoming, Backlog):
            print(
                f"[BacklogManager]: Project '{incoming.project_name}' received. {len(incoming.stories)} stories found."
            )
            stories = incoming.stories

        if not stories:
            print("[BacklogManager]: No more stories in backlog.")
            await ctx.yield_output("PROJECT_COMPLETE")  # type: ignore
            return

        current_story = stories.pop(0)

        await ctx.set_shared_state("pending_stories", [s.model_dump() for s in stories])

        print(f"[BacklogManager]: Starting work on: {current_story.title}")

        await ctx.send_message(current_story)  # type: ignore
