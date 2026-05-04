from agent_framework import AgentSession, WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient
from pydantic import ValidationError

from agents.base import SdlcExecutor
from config import GITHUB_OWNER, repo
from hitl.labels import HitlLabel, HitlMixin
from memory.project import ProjectMemory
from models import (
    CodeIncrement,
    DeploymentStatus,
    HitlDecision,
    HitlOption,
    HitlRequest,
    ReviewerFeedback,
    UserStory,
)
from utils.formatters import build_patch_context, format_acceptance_criteria, format_codebase
from utils.llm_output import last_assistant_json
from utils.logging import log
from utils.prompts import get_prompt
from utils.state import get_workflow_state, set_workflow_state


class Reviewer(SdlcExecutor, HitlMixin):
    def __init__(
        self,
        client: OpenAIChatCompletionClient,
        memory: ProjectMemory,
        repo_name: str | None = None,
        id: str | None = None,
    ):
        self._repo_name = repo_name
        super().__init__(client=client, memory=memory, id=id)

    def _agent_name(self) -> str:
        return "ReviewerAgent"

    def _instructions(self) -> str:
        return get_prompt("reviewer-agent-instructions")

    def _tools(self) -> list | None:
        if not self._repo_name:
            return None
        from tools.mcp_tools import github_mcp_tool

        return [github_mcp_tool("reviewer")]

    async def _run_local(self, story: UserStory, artifact: CodeIncrement | None) -> ReviewerFeedback | None:
        main_tree = repo.read_main_tree()
        codebase_section = (
            "\nExisting committed codebase (for context — judge integration of the "
            "patch against this; do not re-review unchanged files):\n"
            f"{format_codebase(main_tree)}\n"
            if main_tree
            else ""
        )
        prompt = get_prompt(
            "reviewer-review-prompt",
            variables={
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                "code": build_patch_context(artifact) if artifact else "(no code changes)",
                "codebase_section": codebase_section,
            },
        )
        response = await self.agent.run(prompt, options={"temperature": 0.1})
        text = last_assistant_json(response)
        if not text:
            log.error("Reviewer: LLM produced no JSON ReviewerFeedback.")
            return None
        try:
            return ReviewerFeedback.model_validate_json(text)
        except ValidationError as e:
            log.error(f"Reviewer: could not parse ReviewerFeedback: {e}")
            return None

    async def _run_integrated(self, story: UserStory, artifact: CodeIncrement) -> ReviewerFeedback | None:
        """Multi-turn call with GitHub MCP tools. AgentSession preserves tool
        call state across turns; the context manager closes the MCP connection."""
        if not artifact.pr_number:
            log.error(f"Reviewer: integrated mode requires a PR number (got pr_url={artifact.pr_url!r}).")
            return None

        prompt = get_prompt(
            "reviewer-review-pr-prompt",
            variables={
                "owner": GITHUB_OWNER,
                "repo_name": self._repo_name,
                "pr_number": str(artifact.pr_number),
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
            },
        )
        async with self.agent:
            response = await self.agent.run(prompt, session=AgentSession())

        text = last_assistant_json(response)
        if not text:
            log.error("Reviewer: LLM produced no JSON ReviewerFeedback in any assistant message.")
            return None
        try:
            return ReviewerFeedback.model_validate_json(text)
        except ValidationError as e:
            log.error(f"Reviewer: could not parse ReviewerFeedback: {e}")
            return None

    @handler
    async def review_code(
        self, code: CodeIncrement, ctx: WorkflowContext[ReviewerFeedback | DeploymentStatus | HitlRequest]
    ) -> None:
        log.info("Reviewer: analyzing implementation against requirements...")

        state = get_workflow_state(ctx)
        if not state.current_story:
            log.error("Reviewer: no current story in state.")
            await ctx.send_message(ReviewerFeedback(is_approved=False, feedback="Missing requirement context."))
            return

        if self._repo_name:
            result = await self._run_integrated(state.current_story, code)
        else:
            result = await self._run_local(state.current_story, code)

        if result is None:
            log.error("Reviewer: LLM produced no parseable output.")
            await ctx.send_message(ReviewerFeedback(is_approved=False, feedback="Reviewer failed to evaluate code."))
            return

        log.info(f"Reviewer: approved={result.is_approved}")

        if not result.is_approved and state.revision_count >= state.consecutive_rejection_threshold:
            log.warning(f"Reviewer: {state.revision_count} consecutive rejections — escalating to human.")
            state.pending_reviewer_feedback = result.feedback
            set_workflow_state(ctx, state)
            await ctx.send_message(
                HitlRequest(
                    return_to="Reviewer",
                    agent="Reviewer",
                    reason=(
                        f"Consecutive rejection on revision {state.revision_count} — "
                        "possible developer/reviewer oscillation."
                    ),
                    context={
                        "Story": state.current_story.title,
                        "Feedback": result.feedback,
                        "Revisions so far": str(state.revision_count),
                    },
                    options=[
                        HitlOption(
                            label=HitlLabel.TRUST_REVIEWER,
                            description="Keep the rejection — send back to Developer",
                        ),
                        HitlOption(
                            label=HitlLabel.OVERRIDE,
                            description="Override rejection — pass to QA anyway",
                        ),
                        HitlOption(label=HitlLabel.SKIP, description="Skip this story"),
                        HitlOption(label=HitlLabel.ABORT, description="Stop the workflow"),
                    ],
                )
            )
            return

        if result.is_approved and not self._repo_name:
            self._merge_locally(state)
            set_workflow_state(ctx, state)

        await ctx.send_message(result)

    def _merge_locally(self, state) -> None:
        if not state.artifact:
            log.warning("Reviewer: approved but no artifact in state — skipping local merge.")
            return
        story_title = state.current_story.title if state.current_story else ""
        slug = repo.commit(state.artifact.patch, story_title)
        log.info(f"Reviewer: merged to local main as '{slug}'.")

    @handler
    async def handle_hitl_decision(
        self, decision: HitlDecision, ctx: WorkflowContext[ReviewerFeedback | DeploymentStatus]
    ) -> None:
        state = get_workflow_state(ctx)
        story_title = state.current_story.title if state.current_story else "(unknown)"

        original_feedback = state.pending_reviewer_feedback
        state.pending_reviewer_feedback = None
        set_workflow_state(ctx, state)

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="Reviewer"):
            return

        if decision.label == HitlLabel.OVERRIDE:
            log.info("Reviewer: human overrode rejection — forwarding to QA.")
            if not self._repo_name:
                self._merge_locally(state)
                set_workflow_state(ctx, state)
            await ctx.send_message(
                ReviewerFeedback(is_approved=True, feedback="Human override — approved despite reviewer rejection.")
            )
            return

        feedback = original_feedback or "Reviewer rejection confirmed by human (original feedback unavailable)."
        log.info("Reviewer: human confirmed rejection — sending original feedback back to Developer.")
        await ctx.send_message(ReviewerFeedback(is_approved=False, feedback=feedback))
