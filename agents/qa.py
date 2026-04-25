from agent_framework import WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcExecutor
from agents.sandbox_planner import SandboxPlanner
from config import repo
from hitl.labels import HitlLabel, HitlMixin
from models import DeploymentStatus, ExecutionResult, HitlDecision, HitlOption, HitlRequest, ReviewResult, WorkflowState
from sandbox import DockerSandbox
from utils.formatters import build_patch_context
from utils.logging import log
from utils.prompts import get_prompt
from utils.state import get_workflow_state, set_workflow_state


class QAEngineer(SdlcExecutor, HitlMixin):
    def __init__(self, client: OpenAIChatCompletionClient, planner: SandboxPlanner, id: str | None = None):
        super().__init__(client=client, id=id)
        self.sandbox = DockerSandbox(planner=planner)

    def _agent_name(self) -> str:
        return "QAEngineerAgent"

    def _instructions(self) -> str:
        return get_prompt("qa-engineer-agent-instructions")

    @staticmethod
    def _build_snapshot(state: WorkflowState) -> dict[str, str]:
        snapshot = dict(repo.read_main_tree())
        patch = state.artifact.patch
        snapshot.update(patch.added)
        snapshot.update(patch.modified)
        for f in patch.deleted:
            snapshot.pop(f, None)
        return snapshot

    @staticmethod
    def _build_prompt(state: WorkflowState, execution: ExecutionResult) -> str:
        story = state.current_story
        artifact = state.artifact

        if not story or not artifact:
            raise ValueError("QA missing required context")

        return get_prompt(
            "qa-engineer-review-prompt",
            variables={
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": chr(10).join(f"- {c}" for c in story.acceptance_criteria),
                "code": build_patch_context(artifact),
                "tests_passed": str(execution.success),
                "exit_code": str(execution.exit_code),
                "execution_output": execution.output,
            },
        )

    async def _run_verdict(self, state: WorkflowState, execution: ExecutionResult) -> ReviewResult:
        response = await self.agent.run(
            self._build_prompt(state, execution),
            options={
                "response_format": {"type": "json_schema", "schema": ReviewResult.model_json_schema()},
                "temperature": 0.1,
            },
        )
        result = self._parse(response.value, ReviewResult)
        if result is None:
            log.error("QA: LLM returned no output.")
            return ReviewResult(is_approved=False, feedback="QA failed to produce a verdict.")

        log.info(f"QA approved: {result.is_approved} — {result.feedback[:100]}")
        return result

    @handler
    async def verify_tests(self, review: ReviewResult, ctx: WorkflowContext[ReviewResult | HitlRequest]) -> None:
        log.info("QA evaluating test coverage and readiness...")

        if not review.is_approved:
            log.info("QA skipping — Reviewer did not approve.")
            await ctx.send_message(review)
            return

        state = get_workflow_state(ctx)

        if not state.artifact or not state.current_story:
            log.error("QA: missing artifact or story in state.")
            await ctx.send_message(ReviewResult(is_approved=False, feedback="QA: missing context in state."))
            return

        log.info("QA: running sandbox...")
        snapshot = self._build_snapshot(state)
        execution = await self.sandbox.run(
            tree=snapshot,
            acceptance_criteria=state.current_story.acceptance_criteria,
        )

        log.info(f"QA sandbox: success={execution.success} exit_code={execution.exit_code}")
        if execution.test_output:
            log.info(f"QA tests:\n{execution.test_output[:500]}")
        if execution.smoke_output:
            log.info(f"QA smoke:\n{execution.smoke_output[:500]}")

        state.execution_result = execution
        set_workflow_state(ctx, state)

        if "(no test suite detected)" not in execution.test_output:
            tests_passed = "passed" in execution.test_output.lower() or execution.success
        else:
            tests_passed = True
        smoke_failed = "SMOKE FAIL" in execution.smoke_output

        if tests_passed and smoke_failed:
            log.warning("QA: tests pass but smoke tests failed — requesting human input.")
            await ctx.send_message(
                HitlRequest(
                    return_to="QA",
                    agent="QA",
                    reason="Tests passed but smoke tests returned failures — ambiguous result.",
                    context={
                        "Story": state.current_story.title,
                        "Smoke output": execution.smoke_output[:500],
                    },
                    options=[
                        HitlOption(
                            label=HitlLabel.RETRY, description="Send back to Developer to fix failing endpoints"
                        ),
                        HitlOption(label=HitlLabel.APPROVE, description="Override — approve despite smoke failures"),
                        HitlOption(label=HitlLabel.REJECT, description="Reject and send back to Developer"),
                        HitlOption(label=HitlLabel.ABORT, description="Stop the workflow"),
                    ],
                )
            )
            return

        await ctx.send_message(await self._run_verdict(state, execution))

    @handler
    async def handle_hitl_decision(
        self, decision: HitlDecision, ctx: WorkflowContext[ReviewResult | DeploymentStatus]
    ) -> None:
        state = get_workflow_state(ctx)
        story_title = state.current_story.title if state.current_story else "(unknown)"

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="QA"):
            return

        if decision.label == HitlLabel.APPROVE:
            log.info("QA: human overrode smoke failures — approving.")
            await ctx.send_message(
                ReviewResult(is_approved=True, feedback="Human override approved despite smoke test failures.")
            )
            return

        if decision.label == HitlLabel.REJECT:
            execution = state.execution_result
            await ctx.send_message(
                ReviewResult(
                    is_approved=False,
                    feedback=f"Rejected at QA gate by human. Smoke: {execution.smoke_output if execution else 'N/A'}",
                )
            )
            return

        execution = state.execution_result
        smoke_tail = execution.smoke_output[-500:] if execution else "(no execution output)"
        await ctx.send_message(
            ReviewResult(
                is_approved=False,
                feedback=f"QA retry requested: smoke tests failed. Fix the failing endpoints.\n{smoke_tail}",
            )
        )
