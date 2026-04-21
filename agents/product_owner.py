from agent_framework import Agent, Executor, WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from config import STANDARDS_PATH
from memory import ProjectMemory
from models import Backlog, DeploymentStatus, HitlDecision, HitlOption, HitlRequest
from utils import get_prompt, get_workflow_state, log, set_workflow_state

_MIN_STORIES = 5


class ProductOwner(Executor):
    def __init__(
        self,
        client: OpenAIChatCompletionClient,
        memory: ProjectMemory,
        id: str | None = None,
    ):
        super().__init__(id=id or "ProductOwner")
        self.client = client
        self.memory = memory
        self._standards = self._load_standards()
        self.agent = Agent(
            name="ProductOwnerAgent",
            instructions=get_prompt(
                "product-owner-agent-instructions",
                variables={
                    "project_constitution": self._standards
                    or "(no project constitution provided — proceed with best judgement)"
                },
            ),
            client=self.client,
            context_providers=memory.context_providers_for("ProductOwnerAgent"),
        )

    @staticmethod
    def _load_standards() -> str:
        if STANDARDS_PATH.exists():
            return STANDARDS_PATH.read_text(encoding="utf-8").strip()
        log.warning("ProductOwner: standards.md not found — proceeding without project constitution.")
        return ""

    @handler
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog | HitlRequest | DeploymentStatus]) -> None:
        log.info(f"Decomposing project goal: {goal}")
        backlog = await self._generate_backlog(goal)
        log.info(f"Created backlog with {len(backlog.stories)} stories.")
        await self._emit_or_gate(backlog, goal, ctx)

    @handler
    async def handle_hitl_decision(
        self, decision: HitlDecision, ctx: WorkflowContext[Backlog | HitlRequest | DeploymentStatus]
    ) -> None:
        state = get_workflow_state(ctx)
        backlog = state.pending_backlog
        goal = state.pending_goal or ""
        state.pending_backlog = None
        set_workflow_state(ctx, state)

        if decision.label == "Abort":
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="ABORTED",
                    details="Workflow aborted by human at backlog generation.",
                )
            )
            return

        if decision.label == "Regenerate":
            log.info("ProductOwner: regenerating backlog on human request.")
            backlog = await self._generate_backlog(
                f"IMPORTANT: produce at least {_MIN_STORIES} stories.\n\nOriginal goal: {goal}",
                temperature=0.3,
            )
            log.info(f"Regenerated backlog: {len(backlog.stories)} stories.")
            await self._emit_or_gate(backlog, goal, ctx)
            return

        if backlog:
            await ctx.send_message(backlog)

    async def _generate_backlog(self, prompt: str, temperature: float = 0.1) -> Backlog:
        response = await self.agent.run(
            prompt,
            options={
                "response_format": {"type": "json_schema", "schema": Backlog.model_json_schema()},
                "temperature": temperature,
            },
        )
        if not response.value:
            raise ValueError("Failed to generate a valid project backlog.")
        backlog = Backlog(**response.value) if isinstance(response.value, dict) else response.value
        for i, story in enumerate(backlog.stories):
            story.issue_number = i + 1
        return backlog

    async def _emit_or_gate(
        self, backlog: Backlog, goal: str, ctx: WorkflowContext[Backlog | HitlRequest | DeploymentStatus]
    ) -> None:
        if len(backlog.stories) >= _MIN_STORIES:
            await ctx.send_message(backlog)
            return

        log.warning(f"ProductOwner: only {len(backlog.stories)} stories generated (minimum expected: {_MIN_STORIES}).")
        story_list = "\n".join(f"  {i + 1}. {s.title}" for i, s in enumerate(backlog.stories))
        state = get_workflow_state(ctx)
        state.pending_backlog = backlog
        state.pending_goal = goal
        set_workflow_state(ctx, state)
        await ctx.send_message(
            HitlRequest(
                return_to="ProductOwner",
                agent="ProductOwner",
                reason=f"Only {len(backlog.stories)} stories generated — the goal may be too vague or too narrow.",
                context={
                    "Stories": f"{len(backlog.stories)} stories\n{story_list}",
                    "Goal": goal,
                },
                options=[
                    HitlOption(label="Proceed", description="Accept the backlog as-is and continue"),
                    HitlOption(label="Regenerate", description="Discard and regenerate the backlog"),
                    HitlOption(label="Abort", description="Stop the workflow"),
                ],
            )
        )
