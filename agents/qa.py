from agent_framework import Agent, Executor, handler, WorkflowContext
from utils import (
    CURRENT_ARTIFACT,
)
from models import ReviewResult, CodeIncrement
from agent_framework.openai import OpenAIChatClient
from utils import log, get_prompt


class QAEngineer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "QA")
        self.client = client
        qa_instructions = get_prompt(
            "qa-engineer-agent-instructions"
        )  # latest version by default
        self.agent = Agent(
            name="QAEngineerAgent",
            instructions=qa_instructions,
            client=self.client,
        )

    @handler
    async def verify_tests(
        self, review: ReviewResult, ctx: WorkflowContext[ReviewResult]
    ) -> None:
        log.info("Review approved. Verifying test coverage and execution logic...")

        try:
            artifact_data = ctx.get_state(CURRENT_ARTIFACT)
            code_increment = CodeIncrement(**artifact_data)
        except KeyError:
            log.error("Error - No code artifact found in state.")
            await ctx.send_message(
                ReviewResult(
                    is_approved=False, feedback="QA could not find the code artifact."
                )
            )
            return

        patch = code_increment.patch

        code_context = "\n\n".join(
            [f"ADDED file: {n}\n{c}" for n, c in patch.added.items()]
            + [f"MODIFIED file: {n}\n{c}" for n, c in patch.modified.items()]
        )

        response = await self.agent.run(
            f"code: \n{code_context}",
            options={"response_format": ReviewResult, "temperature": 0.1},
        )

        if response.value:
            result: ReviewResult = response.value
            log.info(f"Verification Results: {result.is_approved}")
            await ctx.send_message(result)
