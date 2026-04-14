from agent_framework import Agent, Executor, handler, WorkflowContext
from models import Backlog
from agent_framework.openai import OpenAIChatClient
from utils import log, get_prompt
from hitl import request_human_input
from memory import ProjectMemory

_MIN_STORIES = 5


class ProductOwner(Executor):
    def __init__(
        self, client: OpenAIChatClient, memory: ProjectMemory, id: str | None = None
    ):
        super().__init__(id=id or "ProductOwner")
        self.client = client
        self.memory = memory
        self.agent = Agent(
            name="ProductOwnerAgent",
            instructions=get_prompt("product-owner-agent-instructions"),
            client=self.client,
            tools=memory.agent_tools(),
        )

    @handler
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog]) -> None:
        log.info(f"Decomposing project goal: {goal}")

        response = await self.agent.run(
            goal, options={"response_format": Backlog, "temperature": 0.1}
        )

        if not response.value:
            raise ValueError("Failed to generate a valid project backlog.")

        backlog: Backlog = response.value
        log.info(
            f"Created backlog for '{backlog.project_name}' with {len(backlog.stories)} stories."
        )

        # HITL gate — warn if fewer stories than expected
        if len(backlog.stories) < _MIN_STORIES:
            log.warning(
                f"ProductOwner: only {len(backlog.stories)} stories generated "
                f"(minimum expected: {_MIN_STORIES})."
            )
            story_list = "\n".join(
                f"  {i + 1}. {s.title}" for i, s in enumerate(backlog.stories)
            )
            decision = await request_human_input(
                agent="ProductOwner",
                reason=f"Only {len(backlog.stories)} stories generated — the goal may be too vague or too narrow.",
                context={
                    "Project": backlog.project_name,
                    "Stories": f"{len(backlog.stories)} stories\n{story_list}",
                    "Goal": goal,
                },
                options=[
                    ("Proceed", "Accept the backlog as-is and continue"),
                    ("Regenerate", "Discard and regenerate the backlog"),
                    ("Abort", "Stop the workflow"),
                ],
            )

            if decision.label == "Regenerate":
                log.info("ProductOwner: regenerating backlog on human request.")
                response2 = await self.agent.run(
                    f"{goal}\n\nIMPORTANT: produce at least {_MIN_STORIES} stories.",
                    options={"response_format": Backlog, "temperature": 0.3},
                )
                if response2.value:
                    backlog = response2.value
                    log.info(f"Regenerated backlog: {len(backlog.stories)} stories.")

            elif decision.label == "Abort":
                raise RuntimeError("Workflow aborted by human at backlog generation.")

        await ctx.send_message(backlog)
