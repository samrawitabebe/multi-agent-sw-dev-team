from agent_framework import Agent, Executor, handler, WorkflowContext
from models import ReviewResult, WorkflowState
from agent_framework.openai import OpenAIChatClient
from utils import (
    log,
    get_prompt,
    get_workflow_state,
    build_patch_context,
)
import textwrap


class QAEngineer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "QA")
        self.client = client

        qa_instructions = get_prompt("qa-engineer-agent-instructions")

        self.agent = Agent(
            name="QAEngineerAgent",
            instructions=qa_instructions,
            client=self.client,
        )

    @staticmethod
    def build_user_prompt(state: WorkflowState) -> str:
        story = state.current_story
        artifact = state.artifact

        if not story or not artifact:
            raise ValueError("QA missing required context")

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
    async def verify_tests(
        self, review: ReviewResult, ctx: WorkflowContext[ReviewResult]
    ) -> None:

        log.info("QA evaluating test coverage and readiness...")

        if not review.is_approved:
            log.info("Skipping QA because review failed.")
            await ctx.send_message(review)
            return

        state = get_workflow_state(ctx)

        response = await self.agent.run(
            self.build_user_prompt(state),
            options={"response_format": ReviewResult, "temperature": 0.1},
        )

        if response.value:
            result: ReviewResult = response.value
            log.info(f"QA approved: {result.is_approved}")
            await ctx.send_message(result)
        else:
            log.error("QA failed to produce valid output.")
            await ctx.send_message(
                ReviewResult(
                    is_approved=False, feedback="QA failed to validate implementation."
                )
            )
