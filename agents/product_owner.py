from agent_framework import Agent, Executor, WorkflowContext, handler
from agent_framework.openai import OpenAIChatClient

from memory import ProjectMemory
from models import Backlog, HitlDecision, HitlOption, HitlRequest
from utils import get_prompt, get_workflow_state, log, set_workflow_state

_MIN_STORIES = 5


class ProductOwner(Executor):
    """
    Decomposes a project goal into a prioritized backlog of user stories.

    On every run the ProductOwner:
      2. Queries mem0 for already-deployed functionality (to avoid duplicates)
      3. Generates a backlog whose acceptance criteria explicitly enforce the
         tech stack and coding rules defined in the constitution

    HITL gate: if the generated backlog has fewer than _MIN_STORIES stories,
    the operator is asked whether to proceed, regenerate, or abort.
    """

    def __init__(self, client: OpenAIChatClient, memory: ProjectMemory, id: str | None = None):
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
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog | HitlRequest]) -> None:
        """Generate the project backlog from the user's goal."""
        log.info(f"ProductOwner: decomposing project goal: {goal!r}")

        response = await self.agent.run(goal, options={"response_format": Backlog, "temperature": 0.1})

        if not response.value:
            raise ValueError("ProductOwner: failed to generate a valid project backlog.")

        backlog: Backlog = response.value
        log.info(f"ProductOwner: created backlog for '{backlog.project_name}' with {len(backlog.stories)} stories.")

        if len(backlog.stories) < _MIN_STORIES:
            log.warning(
                f"ProductOwner: only {len(backlog.stories)} stories generated "
                f"(minimum expected: {_MIN_STORIES}) — requesting human review."
            )
            story_list = "\n".join(f"  {i + 1}. {s.title}" for i, s in enumerate(backlog.stories))

            # Persist the pending backlog so the HitlDecision handler can use it
            state = get_workflow_state(ctx)
            state.pending_backlog = backlog
            set_workflow_state(ctx, state)

            await ctx.send_message(
                HitlRequest(
                    return_to="ProductOwner",
                    agent="ProductOwner",
                    reason=(
                        f"Only {len(backlog.stories)} stories generated "
                        f"(minimum expected: {_MIN_STORIES}). "
                        "The goal may be too vague or too narrow."
                    ),
                    context={
                        "Project": backlog.project_name,
                        "Goal": goal,
                        "Stories": f"{len(backlog.stories)} stories\n{story_list}",
                    },
                    options=[
                        HitlOption(
                            label="Proceed",
                            description="Accept the backlog as-is and continue",
                        ),
                        HitlOption(
                            label="Regenerate",
                            description="Discard and regenerate the backlog",
                        ),
                        HitlOption(
                            label="Abort",
                            description="Stop the workflow",
                        ),
                    ],
                )
            )
            return

        await ctx.send_message(backlog)

    @handler
    async def handle_hitl_decision(self, decision: HitlDecision, ctx: WorkflowContext[Backlog]) -> None:
        """
        Resume after the operator responds to the low-story-count gate.

        Possible paths:
          - Proceed    → forward the already-generated backlog
          - Regenerate → re-run the agent with a higher-story-count instruction
          - Abort      → raise to halt the workflow
        """
        state = get_workflow_state(ctx)
        backlog = state.pending_backlog
        state.pending_backlog = None
        set_workflow_state(ctx, state)

        if decision.label == "Abort":
            raise RuntimeError("Workflow aborted by human at backlog generation.")

        if decision.label == "Regenerate":
            log.info("ProductOwner: regenerating backlog on human request.")
            # Preserve the original goal from the first story's description
            # and re-run with an explicit minimum
            original_goal = backlog.stories[0].description if backlog and backlog.stories else ""

            response = await self.agent.run(
                f"IMPORTANT: You MUST produce at least {_MIN_STORIES} stories.\n\nOriginal goal: {original_goal}",
                options={"response_format": Backlog, "temperature": 0.3},
            )
            if response.value:
                backlog = response.value
                log.info(f"ProductOwner: regenerated backlog with {len(backlog.stories)} stories.")

        # "Proceed" or fallthrough after regeneration
        await ctx.send_message(backlog)
