import asyncio
from agent_framework import Agent, Executor, handler, WorkflowContext
from models import (
    ReviewResult,
    UserStory,
    CodeIncrement,
    WorkflowState,
    DeploymentStatus,
)
from agent_framework.openai import OpenAIChatClient
from utils import (
    log,
    get_prompt,
    get_workflow_state,
    set_workflow_state,
    build_patch_context,
    format_codebase,
)
from config import repo
import textwrap


class Developer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "Developer")
        self.client = client

        developer_instructions = get_prompt("developer-agent-instructions")

        self.agent = Agent(
            name="DeveloperAgent",
            instructions=developer_instructions,
            client=self.client,
        )

    @staticmethod
    def build_user_prompt(
        state: WorkflowState, message: UserStory | ReviewResult
    ) -> str:
        story = state.current_story
        if not story:
            raise ValueError("Developer missing current story")

        if isinstance(message, UserStory):
            return textwrap.dedent(f"""
                Task: Implement the following user story.
                
                Title: {story.title}
                Description: {story.description}
                Acceptance Criteria:
                {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}

                Existing Codebase:
                {format_codebase(repo.read_main_tree())}
                """).strip()
        elif isinstance(message, ReviewResult):
            artifact = state.artifact
            if not artifact:
                raise ValueError("Developer revision requested without artifact")

            code_context = build_patch_context(artifact)

            return textwrap.dedent(f"""
                Task: Revise the implementation based on reviewer feedback.

                Story: {story.title}
                Description: {story.description}
                Acceptance Criteria:
                {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}

                Feedback:
                {message.feedback}

                Previous Code:
                {code_context}

                IMPORTANT: Your response must include ALL files needed (both existing and new/changed).
                Do not omit files that were already correct — include them in 'modified' if changed, or re-include them in 'added' if new.
                """).strip()
        else:
            raise ValueError("Unsupported message type for Developer prompt.")

    @handler
    async def develop(
        self,
        message: UserStory | ReviewResult,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus],
    ) -> None:

        state = get_workflow_state(ctx)

        if isinstance(message, UserStory):
            log.info(f"Implementing new story: {message.title}")
        elif isinstance(message, ReviewResult):
            state.revision_count += 1
            if state.revision_count > state.max_revisions:
                log.error(
                    f"[Dev]: Max revisions ({state.max_revisions}) reached for "
                    f"'{state.current_story.title}'. Skipping story."
                )
                set_workflow_state(ctx, state)
                await ctx.send_message(
                    DeploymentStatus(
                        environment="local",
                        status="SKIPPED",
                        details=f"Story '{state.current_story.title}' skipped after {state.max_revisions} failed revisions.",
                    )
                )
                return
            log.info(f"Revising code based on feedback: {message.feedback[:100]}...")

        try:
            response = await asyncio.wait_for(
                self.agent.run(
                    self.build_user_prompt(state, message),
                    session=None,
                    options={"response_format": CodeIncrement},
                ),
                timeout=150.0,
            )
        except asyncio.TimeoutError:
            log.error("The LLM took too long. Timing out.")
            raise

        if response.value:
            artifact: CodeIncrement = response.value
            log.info(
                f"Developer: patch ready — "
                f"+{len(artifact.patch.added)} added, "
                f"~{len(artifact.patch.modified)} modified, "
                f"-{len(artifact.patch.deleted)} deleted"
            )

            state.artifact = artifact
            set_workflow_state(ctx, state)
            log.info("Implementation complete.")
            await ctx.send_message(artifact)

        else:
            log.error("Developer: failed to generate a valid CodeIncrement.")
            raise ValueError("Developer: failed to generate a valid CodeIncrement.")
