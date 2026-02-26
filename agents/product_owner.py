from agent_framework import Agent, Executor, handler, WorkflowContext
from models import Backlog
from agent_framework.openai import OpenAIChatClient

PO_INSTRUCTIONS = """
    You are a Senior Product Owner skilled in Agile methodologies.
    Your goal is to take a high-level request and break it down into a list of 
    at least 3-5 technical User Stories. Each story must have a clear title, 
    description, and specific acceptance criteria.
    """


class ProductOwner(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "PO")
        self.client = client
        self.agent = Agent(
            name="ProductOwnerAgent", instructions=PO_INSTRUCTIONS, client=self.client
        )

    @handler
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog]) -> None:
        print(f"[PO]: Decomposing project goal: {goal}")

        response = await self.agent.run(
            goal, options={"response_format": Backlog, "temperature": 0.1}
        )

        if response.value:
            backlog: Backlog = response.value
            print(
                f"[PO]: Created backlog for '{backlog.project_name}' with {len(backlog.stories)} stories."
            )
            await ctx.send_message(backlog)
        else:
            raise ValueError("[PO]: Failed to generate a valid project backlog.")
