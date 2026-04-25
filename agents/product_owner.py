from agent_framework import WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcExecutor
from hitl.labels import HitlLabel, HitlMixin
from memory.project import ProjectMemory
from models import Backlog, DeploymentStatus, HitlDecision, HitlOption, HitlRequest
from utils.logging import log
from utils.prompts import get_prompt
from utils.state import get_workflow_state, set_workflow_state

_MIN_STORIES = 5


class ProductOwner(SdlcExecutor, HitlMixin):
    def __init__(self, client: OpenAIChatCompletionClient, memory: ProjectMemory, id: str | None = None):
        super().__init__(client=client, memory=memory, load_standards=True, id=id)

    def _agent_name(self) -> str:
        return "ProductOwnerAgent"

    def _instructions(self) -> str:
        return get_prompt(
            "product-owner-agent-instructions",
            variables={
                "project_constitution": self._standards
                or "(no project constitution provided — proceed with best judgement)"
            },
        )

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

        if await self._handle_terminal_hitl(decision, ctx, story_title="", gate_name="ProductOwner"):
            return

        if decision.label == HitlLabel.REGENERATE:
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
        backlog = self._parse(response.value, Backlog)
        if backlog is None:
            raise ValueError("Failed to generate a valid project backlog.")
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
                    HitlOption(label=HitlLabel.PROCEED, description="Accept the backlog as-is and continue"),
                    HitlOption(label=HitlLabel.REGENERATE, description="Discard and regenerate the backlog"),
                    HitlOption(label=HitlLabel.ABORT, description="Stop the workflow"),
                ],
            )
        )
