import asyncio
import textwrap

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
from hitl import request_human_input
from config import repo
from memory import ProjectMemory


class Developer(Executor):
    def __init__(
        self, client: OpenAIChatClient, memory: ProjectMemory, id: str | None = None
    ):
        super().__init__(id=id or "Developer")
        self.client = client
        self.memory = memory
        self.agent = Agent(
            name="DeveloperAgent",
            instructions=get_prompt("developer-agent-instructions"),
            client=self.client,
            tools=[memory.search_project_memory],
        )

    @staticmethod
    def build_user_prompt(
        state: WorkflowState, message: UserStory | ReviewResult
    ) -> str:
        story = state.current_story
        if not story:
            raise ValueError("Developer missing current story")

        if isinstance(message, UserStory):
            guidance_section = (
                f"\nHuman Guidance:\n{state.human_guidance}\n"
                if state.human_guidance
                else ""
            )
            return textwrap.dedent(f"""
                Task: Implement the following user story.

                Title: {story.title}
                Description: {story.description}
                Acceptance Criteria:
                {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}
                {guidance_section}
                Existing Codebase (for reference only — do NOT copy unchanged files):
                {format_codebase(repo.read_main_tree())}

                CRITICAL: You MUST produce a non-empty patch. If the endpoint or feature
                does not yet exist in the codebase above, add or modify the relevant files.
                An empty patch (0 added, 0 modified, 0 deleted) means you did nothing — that
                is NEVER acceptable for a new story implementation.
                """).strip()

        elif isinstance(message, ReviewResult):
            artifact = state.artifact
            if not artifact:
                raise ValueError("Developer revision requested without artifact")

            guidance_section = (
                f"\nHuman Guidance:\n{state.human_guidance}\n"
                if state.human_guidance
                else ""
            )
            return textwrap.dedent(f"""
                Task: Revise the implementation based on reviewer feedback.

                Story: {story.title}
                Description: {story.description}
                Acceptance Criteria:
                {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}

                Feedback:
                {message.feedback}
                {guidance_section}
                Previous Code:
                {build_patch_context(artifact)}

                IMPORTANT: Your response must include ALL files needed (both existing and new/changed).
                Do not omit files that were already correct — include them in 'modified' if changed,
                or re-include them in 'added' if new.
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

            if state.revision_count >= state.max_revisions:
                log.warning(
                    f"Developer: max revisions ({state.max_revisions}) reached "
                    f"for '{state.current_story.title}' — requesting human input."
                )
                decision = await request_human_input(
                    agent="Developer",
                    reason=f"Max revisions ({state.max_revisions}) reached without passing QA/Review.",
                    context={
                        "Story": state.current_story.title,
                        "Last feedback": message.feedback,
                        "Revisions": state.revision_count,
                    },
                    options=[
                        ("Retry", "Give the developer one more attempt"),
                        ("Guidance", "Provide guidance and retry"),
                        ("Skip", "Skip this story and move to the next"),
                        ("Abort", "Stop the workflow entirely"),
                    ],
                    guidance_prompt="Enter guidance for the developer",
                )
                state.hitl_decisions.append(decision)

                if decision.label == "Skip":
                    set_workflow_state(ctx, state)
                    await ctx.send_message(
                        DeploymentStatus(
                            environment="local",
                            status="SKIPPED",
                            details=f"Story '{state.current_story.title}' skipped by human after {state.max_revisions} revisions.",
                        )
                    )
                    return

                if decision.label == "Abort":
                    set_workflow_state(ctx, state)
                    await ctx.send_message(
                        DeploymentStatus(
                            environment="local",
                            status="ABORTED",
                            details="Workflow aborted by human.",
                        )
                    )
                    return

                if decision.label == "Guidance" and decision.guidance:
                    state.human_guidance = decision.guidance

                # Retry or Guidance — reset revision count so the developer gets fresh attempts
                state.revision_count = 0
                log.info("Developer: retrying with human guidance.")
            else:
                log.info(
                    f"Revising code based on feedback: {message.feedback[:500]}..."
                )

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
            log.error("Developer: LLM timed out.")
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
            # Clear guidance after it has been used
            state.human_guidance = None
            set_workflow_state(ctx, state)
            log.info("Implementation complete.")
            await ctx.send_message(artifact)
        else:
            log.error("Developer: failed to generate a valid CodeIncrement.")
            raise ValueError("Developer: failed to generate a valid CodeIncrement.")
