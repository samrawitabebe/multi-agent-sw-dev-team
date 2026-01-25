from agent_framework import Executor, handler, WorkflowContext
from models import Backlog, UserStory, DeploymentStatus
from agent_framework.openai import OpenAIChatClient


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


class ProductOwner(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "PO")
        self.client = client

    @handler
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog]) -> None:
        print(f"[PO]: Decomposing project goal: {goal}")

        instructions = (
            "You are a Senior Product Owner skilled in Agile methodologies."
            "Your goal is to take a high-level request and break it down into a list of "
            "at least 3-5 technical User Stories. Each story must have a clear title, "
            "description, and specific acceptance criteria."
        )

        po_agent = self.client.create_agent(
            instructions=instructions, response_format=Backlog
        )

        response = await po_agent.run(goal)

        if response.value:
            backlog: Backlog = response.value  # type: ignore
            print(
                f"[PO]: Created backlog for '{backlog.project_name}' with {len(backlog.stories)} stories."
            )
            await ctx.send_message(backlog)
        else:
            raise ValueError("[PO]: Failed to generate a valid project backlog.")
