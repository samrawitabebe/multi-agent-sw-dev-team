from agent_framework import AgentSession, ChatOptions, WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient
from pydantic import ValidationError

from agents.base import SdlcExecutor
from config import GITHUB_OWNER
from hitl.labels import HitlLabel, HitlMixin
from memory.project import ProjectMemory
from models import (
    CodeIncrement,
    DeploymentStatus,
    HitlDecision,
    HitlOption,
    HitlRequest,
    ReviewResult,
    UserStory,
)
from utils.formatters import build_patch_context, format_acceptance_criteria
from utils.llm_output import last_assistant_text, strip_fence
from utils.logging import log
from utils.prompts import get_prompt
from utils.state import get_workflow_state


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

        if self._repo_name:
            result = await self._run_integrated(state.current_story, code)
        else:
            result = await self._run_local(state.current_story, state.artifact)

        if result is None:
            log.error("Reviewer failed to produce valid output.")
            await ctx.send_message(ReviewResult(is_approved=False, feedback="Reviewer failed to evaluate code."))
            return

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
                        HitlOption(
                            label=HitlLabel.TRUST_REVIEWER, description="Keep the rejection — send back to Developer"
                        ),
                        HitlOption(label=HitlLabel.OVERRIDE, description="Override rejection — pass this to QA"),
                        HitlOption(label=HitlLabel.SKIP, description="Skip this story"),
                        HitlOption(label=HitlLabel.ABORT, description="Stop the workflow"),
                    ],
                )
            )
            return

        await ctx.send_message(result)

    async def _run_local(self, story: UserStory, artifact: CodeIncrement | None) -> ReviewResult | None:
        prompt = get_prompt(
            "reviewer-review-prompt",
            variables={
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                "code": build_patch_context(artifact) if artifact else "(no code changes)",
            },
        )
        options: ChatOptions[ReviewResult] = {
            "response_format": ReviewResult,
            "temperature": 0.1,
        }
        response = await self.agent.run(prompt, options=options)
        return self._parse(response.value, ReviewResult)

    async def _run_integrated(self, story: UserStory, artifact: CodeIncrement) -> ReviewResult | None:
        if not artifact.pr_number:
            log.error(f"Reviewer: integrated mode requires a pr_url (got {artifact.pr_url!r}).")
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

        text = last_assistant_text(response)
        if not text:
            return None
        try:
            return ReviewResult.model_validate_json(strip_fence(text))
        except ValidationError as e:
            log.error(f"Reviewer: invalid ReviewResult: {e}")
            return None

    @handler
    async def handle_hitl_decision(
        self, decision: HitlDecision, ctx: WorkflowContext[ReviewResult | DeploymentStatus]
    ) -> None:
        state = get_workflow_state(ctx)
        story_title = state.current_story.title if state.current_story else "(unknown)"

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="Reviewer"):
            return

        if decision.label == HitlLabel.OVERRIDE:
            log.info("Reviewer: human overrode rejection — passing to QA.")
            await ctx.send_message(ReviewResult(is_approved=True, feedback="Human override."))
            return

        await ctx.send_message(ReviewResult(is_approved=False, feedback="Reviewer rejection confirmed by human."))
