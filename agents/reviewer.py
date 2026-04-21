import textwrap

from agent_framework import Agent, Executor, WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from memory import ProjectMemory
from models import CodeIncrement, DeploymentStatus, HitlDecision, HitlOption, HitlRequest, ReviewResult
from utils import (
    build_patch_context,
    get_prompt,
    get_workflow_state,
    log,
)


class Reviewer(Executor):
    def __init__(self, client: OpenAIChatCompletionClient, memory: ProjectMemory, id: str | None = None):
        super().__init__(id=id or "Reviewer")
        self.client = client
        self.memory = memory
        self.agent = Agent(
            name="ReviewerAgent",
            instructions=get_prompt("reviewer-agent-instructions"),
            client=self.client,
            context_providers=memory.context_providers_for("ReviewerAgent"),
        )

    @staticmethod
    def build_user_prompt(story, artifact: CodeIncrement | None) -> str:
        return textwrap.dedent(f"""
            Requirements:
            Title: {story.title}
            Description: {story.description}
            Acceptance Criteria:
            {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}

            Code:
            {build_patch_context(artifact) if artifact else "(no code changes)"}
            """).strip()

    @handler
    async def review_code(
        self, code: CodeIncrement, ctx: WorkflowContext[ReviewResult | DeploymentStatus | HitlRequest]
    ) -> None:
        log.info("Analyzing implementation against requirements...")

        state = get_workflow_state(ctx)
        if not state.current_story:
            log.error("Reviewer: no current story in state.")
            await ctx.send_message(ReviewResult(is_approved=False, feedback="Missing requirement context."))
            return

        response = await self.agent.run(
            self.build_user_prompt(state.current_story, state.artifact),
            options={
                "response_format": {"type": "json_schema", "schema": ReviewResult.model_json_schema()},
                "temperature": 0.1,
            },
        )

        if not response.value:
            log.error("Reviewer failed to produce valid output.")
            await ctx.send_message(ReviewResult(is_approved=False, feedback="Reviewer failed to evaluate code."))
            return

        result: ReviewResult = ReviewResult(**response.value) if isinstance(response.value, dict) else response.value
        log.info(f"Reviewer approved: {result.is_approved}")

        if not result.is_approved and state.revision_count >= 2:
            log.warning(f"Reviewer: consecutive rejection (revision {state.revision_count}) — requesting human review.")
            await ctx.send_message(
                HitlRequest(
                    return_to="Reviewer",
                    agent="Reviewer",
                    reason=f"Consecutive rejection on revision {state.revision_count} — possible oscillation.",
                    context={
                        "Story": state.current_story.title,
                        "Feedback": result.feedback,
                        "Revisions so far": str(state.revision_count),
                    },
                    options=[
                        HitlOption(label="Trust reviewer", description="Keep the rejection — send back to Developer"),
                        HitlOption(label="Override", description="Override rejection — pass this to QA"),
                        HitlOption(label="Skip", description="Skip this story"),
                        HitlOption(label="Abort", description="Stop the workflow"),
                    ],
                )
            )
            return

        await ctx.send_message(result)

    @handler
    async def handle_hitl_decision(
        self, decision: HitlDecision, ctx: WorkflowContext[ReviewResult | DeploymentStatus]
    ) -> None:
        if decision.label == "Override":
            log.info("Reviewer: human overrode rejection — passing to QA.")
            await ctx.send_message(ReviewResult(is_approved=True, feedback="Human override."))
            return

        if decision.label == "Skip":
            state = get_workflow_state(ctx)
            story_title = state.current_story.title if state.current_story else "(unknown)"
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="SKIPPED",
                    details=f"Story '{story_title}' skipped by human at review gate.",
                )
            )
            return

        if decision.label == "Abort":
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="ABORTED",
                    details="Workflow aborted by human at review gate.",
                )
            )
            return

        await ctx.send_message(ReviewResult(is_approved=False, feedback="Reviewer rejection confirmed by human."))
