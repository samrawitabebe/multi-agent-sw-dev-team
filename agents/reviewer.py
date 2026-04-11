from agent_framework import Agent, Executor, handler, WorkflowContext
from models import ReviewResult, CodeIncrement
from agent_framework.openai import OpenAIChatClient
from utils import log, get_prompt, get_workflow_state, build_patch_context
import textwrap


class Reviewer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "Reviewer")
        self.client = client

        reviewer_instructions = get_prompt("reviewer-agent-instructions")

        self.agent = Agent(
            name="ReviewerAgent",
            instructions=reviewer_instructions,
            client=self.client,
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
        self, code: CodeIncrement, ctx: WorkflowContext[ReviewResult]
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

        if response.value:
            result: ReviewResult = response.value
            log.info(f"Reviewer approved: {result.is_approved}")
            await ctx.send_message(result)
        else:
            log.error("Reviewer failed to produce valid output.")
            await ctx.send_message(
                ReviewResult(
                    is_approved=False, feedback="Reviewer failed to evaluate code."
                )
            )
