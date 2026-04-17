import asyncio
import textwrap

from agent_framework import Agent, Executor, WorkflowContext, handler
from agent_framework.openai import OpenAIChatClient

from config import repo
from memory import ProjectMemory
from models import (
    CodeIncrement,
    DeploymentStatus,
    HitlDecision,
    HitlOption,
    HitlRequest,
    ReviewResult,
    UserStory,
    WorkflowState,
)
from utils import (
    build_patch_context,
    format_codebase,
    get_prompt,
    get_workflow_state,
    log,
    set_workflow_state,
)


class Developer(Executor):
    """
    Implements user stories by writing source code patches.

    HITL gate: triggered when the revision counter reaches max_revisions
    without passing review/QA. The operator is asked to retry, provide
    guidance, skip the story, or abort the workflow.
    """

    def __init__(self, client: OpenAIChatClient, memory: ProjectMemory, id: str | None = None):
        super().__init__(id=id or "Developer")
        self.client = client
        self.memory = memory
        self.agent = Agent(
            name="DeveloperAgent",
            instructions=get_prompt("developer-agent-instructions"),
            client=self.client,
            context_providers=memory.context_providers_for("DeveloperAgent"),
        )

    @staticmethod
    def _build_user_prompt(state: WorkflowState, message: UserStory | ReviewResult) -> str:
        story = state.current_story

        guidance_section = f"\nHuman Guidance:\n{state.human_guidance}\n" if state.human_guidance else ""

        if isinstance(message, UserStory):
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
                raise ValueError("Developer: revision requested but no artifact in state.")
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

        raise ValueError(f"Developer: unsupported message type: {type(message)}")

    async def _run_agent(self, prompt: str) -> CodeIncrement:
        """Run the LLM agent with a timeout and return a validated CodeIncrement."""
        try:
            response = await asyncio.wait_for(
                self.agent.run(
                    prompt,
                    session=None,
                    options={"response_format": {"type": "json_schema", "schema": CodeIncrement.model_json_schema()}},
                ),
                timeout=150.0,
            )
        except asyncio.TimeoutError:
            log.error("Developer: LLM timed out.")
            raise

        if not response.value:
            raise ValueError("Developer: LLM returned no valid CodeIncrement.")

        return CodeIncrement(**response.value) if isinstance(response.value, dict) else response.value

    @handler
    async def develop(
        self,
        message: UserStory | ReviewResult,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        """
        Implement a new story or revise based on reviewer/QA feedback.

        If the revision limit is reached, forward a HitlRequest to HumanGate
        and suspend; the decision arrives via handle_hitl_decision().
        """
        state = get_workflow_state(ctx)

        if isinstance(message, UserStory):
            log.info(f"Developer: implementing new story: {message.title!r}")

        elif isinstance(message, ReviewResult):
            state.revision_count += 1
            set_workflow_state(ctx, state)

            if state.revision_count >= state.max_revisions:
                log.warning(
                    f"Developer: max revisions ({state.max_revisions}) reached "
                    f"for '{state.current_story.title}' — requesting human input."
                )
                await ctx.send_message(
                    HitlRequest(
                        return_to="Developer",
                        agent="Developer",
                        reason=(f"Max revisions ({state.max_revisions}) reached without passing Review/QA."),
                        context={
                            "Story": state.current_story.title,
                            "Last feedback": message.feedback,
                            "Revisions so far": str(state.revision_count),
                        },
                        options=[
                            HitlOption(label="Retry", description="Give the developer one more attempt"),
                            HitlOption(label="Guidance", description="Provide guidance and retry"),
                            HitlOption(label="Skip", description="Skip this story and move to the next"),
                            HitlOption(label="Abort", description="Stop the workflow entirely"),
                        ],
                        guidance_prompt="Enter guidance for the developer",
                    )
                )
                return

            log.info(f"Developer: revising code (revision {state.revision_count}): {message.feedback[:120]}...")

        artifact = await self._run_agent(self._build_user_prompt(state, message))

        log.info(
            f"Developer: patch ready — "
            f"+{len(artifact.patch.added)} added, "
            f"~{len(artifact.patch.modified)} modified, "
            f"-{len(artifact.patch.deleted)} deleted"
        )

        state = get_workflow_state(ctx)
        state.artifact = artifact
        state.human_guidance = None  # consumed; clear for next iteration
        set_workflow_state(ctx, state)

        await ctx.send_message(artifact)

    @handler
    async def handle_hitl_decision(
        self,
        decision: HitlDecision,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus],
    ) -> None:
        """
        Resume after the operator responds to the max-revisions gate.

        Possible paths:
          - Retry    → reset revision count and re-run with existing context
          - Guidance → store guidance, reset count, re-run
          - Skip     → emit DeploymentStatus(SKIPPED) → BacklogManager
          - Abort    → emit DeploymentStatus(ABORTED) → End
        """
        state = get_workflow_state(ctx)
        if not state.current_story:
            log.error("Developer: received HITL decision but no current story in state.")
            return

        if decision.label == "Skip":
            log.info("Developer: story skipped by human.")
            set_workflow_state(ctx, state)
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="SKIPPED",
                    details=(
                        f"Story '{state.current_story.title}' skipped by human after {state.max_revisions} revisions."
                    ),
                )
            )
            return

        if decision.label == "Abort":
            log.info("Developer: workflow aborted by human.")
            set_workflow_state(ctx, state)
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="ABORTED",
                    details="Workflow aborted by human.",
                )
            )
            return

        # Retry or Guidance — reset revision count so fresh attempts are allowed
        state.revision_count = 0
        if decision.label == "Guidance" and decision.guidance:
            state.human_guidance = decision.guidance
            log.info(f"Developer: retrying with human guidance: {decision.guidance!r}")
        else:
            log.info("Developer: retrying on human request.")

        set_workflow_state(ctx, state)

        # Re-implement from the current story using the latest ReviewResult feedback
        # The last known artifact is still in state.artifact; build from scratch
        story = state.current_story
        prompt = self._build_user_prompt(
            state,
            # Re-run as if receiving the story fresh (guidance is now in state)
            story,
        )
        artifact = await self._run_agent(prompt)

        log.info(
            f"Developer: retry patch ready — "
            f"+{len(artifact.patch.added)} added, "
            f"~{len(artifact.patch.modified)} modified, "
            f"-{len(artifact.patch.deleted)} deleted"
        )

        state = get_workflow_state(ctx)
        state.artifact = artifact
        state.human_guidance = None
        set_workflow_state(ctx, state)

        await ctx.send_message(artifact)
