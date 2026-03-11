from agent_framework import Agent, Executor, handler, WorkflowContext
from models import Backlog
from agent_framework.openai import OpenAIChatClient
from utils import log, get_prompt


class ProductOwner(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "ProductOwner")
        self.client = client
        product_owner_instructions = get_prompt(
            "product-owner-agent-instructions"
        )  # latest version by default
        self.agent = Agent(
            name="ProductOwnerAgent",
            instructions=product_owner_instructions,
            client=self.client,
        )

    @handler
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog]) -> None:
        log.info(f"Decomposing project goal: {goal}")

        response = await self.agent.run(
            goal, options={"response_format": Backlog, "temperature": 0.1}
        )

        if response.value:
            backlog: Backlog = response.value
            log.info(
                f"Created backlog for '{backlog.project_name}' with {len(backlog.stories)} stories."
            )
            await ctx.send_message(backlog)
        else:
            raise ValueError("Failed to generate a valid project backlog.")
