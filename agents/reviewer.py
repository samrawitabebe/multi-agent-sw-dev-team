from agent_framework import WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcExecutor
from hitl.labels import HitlLabel, HitlMixin
from memory.project import ProjectMemory
from models import CodeIncrement, DeploymentStatus, HitlDecision, HitlOption, HitlRequest, ReviewResult
from utils.formatters import build_patch_context
from utils.logging import log
from utils.prompts import get_prompt
from utils.state import get_workflow_state


class Reviewer(SdlcExecutor, HitlMixin):
    def __init__(self, client: OpenAIChatCompletionClient, memory: ProjectMemory, id: str | None = None):
        super().__init__(client=client, memory=memory, id=id)

    def _agent_name(self) -> str:
        return "ReviewerAgent"

    def _instructions(self) -> str:
        return get_prompt("reviewer-agent-instructions")

    @staticmethod
    def _build_user_prompt(story, artifact: CodeIncrement | None) -> str:
        return get_prompt(
            "reviewer-review-prompt",
            variables={
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": chr(10).join(f"- {c}" for c in story.acceptance_criteria),
                "code": build_patch_context(artifact) if artifact else "(no code changes)",
            },
        )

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
            self._build_user_prompt(state.current_story, state.artifact),
            options={
                "response_format": {"type": "json_schema", "schema": ReviewResult.model_json_schema()},
                "temperature": 0.1,
            },
        )

        result = self._parse(response.value, ReviewResult)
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
