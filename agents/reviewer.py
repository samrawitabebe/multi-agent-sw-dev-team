from agent_framework import Agent, Executor, handler, WorkflowContext
from models import ReviewResult, CodeIncrement, DeploymentStatus
from agent_framework.openai import OpenAIChatClient
from utils import (
    log,
    get_prompt,
    get_workflow_state,
    set_workflow_state,
    build_patch_context,
)
from hitl import request_human_input
from memory import ProjectMemory
import textwrap


class Reviewer(Executor):
    def __init__(
        self, client: OpenAIChatClient, memory: ProjectMemory, id: str | None = None
    ):
        super().__init__(id=id or "Reviewer")
        self.client = client
        self.memory = memory
        self.agent = Agent(
            name="ReviewerAgent",
            instructions=get_prompt("reviewer-agent-instructions"),
            client=self.client,
            tools=memory.agent_tools(),
        )

    @staticmethod
    def build_user_prompt(story, artifact: CodeIncrement) -> str:
        return textwrap.dedent(f"""
            Requirements:
            Title: {story.title}
            Description: {story.description}
            Acceptance Criteria:
            {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}

            Code:
            {build_patch_context(artifact)}
            """).strip()

    @handler
    async def review_code(
        self, code: CodeIncrement, ctx: WorkflowContext[ReviewResult | DeploymentStatus]
    ) -> None:
        log.info("Analyzing implementation against requirements...")

        state = get_workflow_state(ctx)
        if not state.current_story:
            log.error("Reviewer: no current story in state.")
            await ctx.send_message(
                ReviewResult(is_approved=False, feedback="Missing requirement context.")
            )
            return

        response = await self.agent.run(
            self.build_user_prompt(state.current_story, state.artifact),
            options={"response_format": ReviewResult, "temperature": 0.1},
        )

        if not response.value:
            log.error("Reviewer failed to produce valid output.")
            await ctx.send_message(
                ReviewResult(
                    is_approved=False, feedback="Reviewer failed to evaluate code."
                )
            )
            return

        result: ReviewResult = response.value
        log.info(f"Reviewer approved: {result.is_approved}")

        # HITL gate — trigger on second consecutive rejection
        # revision_count > 1 means the developer has already revised at least once
        if not result.is_approved and state.revision_count >= 2:
            log.warning(
                f"Reviewer: consecutive rejection (revision {state.revision_count}) — "
                "requesting human review."
            )
            decision = await request_human_input(
                agent="Reviewer",
                reason=f"Consecutive rejection on revision {state.revision_count} — possible oscillation.",
                context={
                    "Story": state.current_story.title,
                    "Feedback": result.feedback,
                    "Revisions so far": state.revision_count,
                },
                options=[
                    ("Trust reviewer", "Keep the rejection — send back to Developer"),
                    ("Override", "Override rejection — pass this to QA"),
                    ("Skip", "Skip this story"),
                ],
            )
            state.hitl_decisions.append(decision)
            set_workflow_state(ctx, state)

            if decision.label == "Override":
                log.info("Reviewer: human overrode rejection — passing to QA.")
                await ctx.send_message(
                    ReviewResult(
                        is_approved=True,
                        feedback=f"Human override. Original feedback: {result.feedback}",
                    )
                )
                return

            if decision.label == "Skip":
                await ctx.send_message(
                    DeploymentStatus(
                        environment="local",
                        status="SKIPPED",
                        details=f"Story '{state.current_story.title}' skipped by human at review gate.",
                    )
                )
                return

        await ctx.send_message(result)
