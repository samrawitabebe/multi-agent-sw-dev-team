from agent_framework import Agent, Executor, handler, WorkflowContext
from utils import (
    get_current_story,
)
from models import ReviewResult, CodeIncrement
from agent_framework.openai import OpenAIChatClient
from utils import log, get_prompt


class Reviewer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "Reviewer")
        self.client = client
        reviewew_instructions = get_prompt(
            "reviewer-agent-instructions"
        )  # latest version by default
        self.agent = Agent(
            name="ReviewerAgent", instructions=reviewew_instructions, client=self.client
        )

    @handler
    async def review_code(
        self, code: CodeIncrement, ctx: WorkflowContext[ReviewResult]
    ) -> None:
        log.info("Analyzing implementation against requirements...")

        story_data = get_current_story(ctx)
        patch = code.patch

        code_context = "\n\n".join(
            [f"ADDED file: {n}\n{c}" for n, c in patch.added.items()]
            + [f"MODIFIED file: {n}\n{c}" for n, c in patch.modified.items()]
        )
        deleted_context = "\n".join(patch.deleted)

        prompt = (
            f"Requirements: {story_data}\n\n"
            f"Changed Files:\n{code_context}\n\n"
            f"Deleted Files:\n{deleted_context}"
        )

        response = await self.agent.run(
            prompt, options={"response_format": ReviewResult, "temperature": 0.1}
        )

        if response.value:
            result: ReviewResult = response.value
            log.info(f"Approved: {result.is_approved}")
            await ctx.send_message(result)
