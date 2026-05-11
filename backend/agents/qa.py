from agent_framework import WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcExecutor
from agents.sandbox_planner import SandboxPlanner
from config import GITHUB_OWNER, GITHUB_TOKEN, repo
from hitl.labels import HitlLabel, HitlMixin
from models import (
    DeploymentStatus,
    ExecutionResult,
    HitlDecision,
    HitlOption,
    HitlRequest,
    QAFeedback,
    ReviewerFeedback,
    WorkflowState,
)
from prompts import get_prompt
from repos.github import clone_repo
from sandbox import DockerSandbox
from utils.formatters import build_patch_context
from utils.logging import log
from utils.state import get_workflow_state, set_workflow_state


class QAEngineer(SdlcExecutor, HitlMixin):
    def __init__(
        self,
        client: OpenAIChatCompletionClient,
        planner: SandboxPlanner,
        repo_name: str | None = None,
        id: str | None = None,
    ):
        super().__init__(client=client, id=id)
        self.sandbox = DockerSandbox(planner=planner)
        self._repo_name = repo_name

    def _agent_name(self) -> str:
        return "QAEngineerAgent"

    def _instructions(self) -> str:
        return get_prompt("qa-engineer-agent-instructions")

    async def _fetch_main_tree(self) -> dict[str, str]:
        assert self._repo_name is not None and GITHUB_TOKEN and GITHUB_OWNER, (
            "QA: integrated mode requires repo_name, GITHUB_TOKEN, and GITHUB_OWNER"
        )
        return await clone_repo(GITHUB_OWNER, self._repo_name, GITHUB_TOKEN)

    @staticmethod
    def _build_verdict_prompt(state: WorkflowState, execution: ExecutionResult) -> str:
        story = state.current_story
        artifact = state.artifact
        if not story or not artifact:
            raise ValueError("QA: missing story or artifact in state.")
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

    async def _run_verdict(self, state: WorkflowState, execution: ExecutionResult) -> QAFeedback:
        response = await self.agent.run(
            self._build_verdict_prompt(state, execution),
            options={
                "response_format": {"type": "json_schema", "schema": QAFeedback.model_json_schema()},
                "temperature": 0.1,
            },
        )
        result = self._parse(response.value, QAFeedback)
        if result is None:
            log.error("QA: LLM returned no parseable output.")
            return QAFeedback(is_approved=False, feedback="QA failed to produce a verdict.")
        log.info(f"QA verdict: approved={result.is_approved} — {result.feedback[:100]}")
        return result

    async def _acquire_snapshot(
        self, ctx: WorkflowContext[QAFeedback | DeploymentStatus | HitlRequest]
    ) -> dict[str, str] | None:
        if self._repo_name:
            log.info(f"QA: cloning merged main from {GITHUB_OWNER}/{self._repo_name}...")
            try:
                return await self._fetch_main_tree()
            except RuntimeError as e:
                log.error(str(e))
                await ctx.send_message(QAFeedback(is_approved=False, feedback=str(e)))
                return None

        tree = repo.read_main_tree()
        if not tree:
            log.error("QA: local main is empty — reviewer should have merged before QA.")
            await ctx.send_message(QAFeedback(is_approved=False, feedback="QA: local main is empty."))
            return None
        return tree

    async def _run_verify(self, ctx: WorkflowContext[QAFeedback | DeploymentStatus | HitlRequest]) -> None:
        """The actual verification logic, callable both from the main handler
        and from the Retry branch of the HITL handler."""
        state = get_workflow_state(ctx)
        if not state.current_story:
            log.error("QA: no current story in state.")
            await ctx.send_message(QAFeedback(is_approved=False, feedback="QA: missing story in state."))
            return

        snapshot = await self._acquire_snapshot(ctx)
        if snapshot is None:
            return

        log.info(f"QA: running sandbox on {len(snapshot)} files...")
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

        if execution.success:
            log.info("QA: sandbox succeeded — auto-approving.")
            await ctx.send_message(QAFeedback(is_approved=True, feedback="Sandbox tests and smoke checks passed."))
            return

        if "SERVER_START_FAILED" in execution.smoke_output:
            log.warning("QA: server failed to start — rejecting without LLM verdict.")
            feedback = (
                "The server failed to start in the sandbox. No HTTP-based acceptance "
                "criterion can be met until the runtime boots. Smoke output:\n"
                f"{execution.smoke_output[-500:]}"
            )
            state.qa_feedback_history.append(feedback)
            set_workflow_state(ctx, state)
            await ctx.send_message(QAFeedback(is_approved=False, feedback=feedback))
            return

        verdict = await self._run_verdict(state, execution)
        if not verdict.is_approved:
            state.qa_feedback_history.append(verdict.feedback)
            set_workflow_state(ctx, state)
        await ctx.send_message(verdict)

    @handler
    async def verify_tests(
        self,
        review: ReviewerFeedback,
        ctx: WorkflowContext[QAFeedback | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        story_title = state.current_story.title if state.current_story else "(unknown)"
        try:
            await self._run_verify(ctx)
        except Exception as e:
            await self._emit_failure_hitl(
                ctx,
                agent_name="QAEngineer",
                return_to="QAEngineer",
                story_title=story_title,
                exc=e,
                extra_options=[
                    HitlOption(label=HitlLabel.OVERRIDE, description="Force-approve and proceed to deploy"),
                ],
            )

    @handler
    async def handle_hitl_decision(
        self,
        decision: HitlDecision,
        ctx: WorkflowContext[QAFeedback | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        story_title = state.current_story.title if state.current_story else "(unknown)"

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="QAEngineer"):
            return

        if decision.label == HitlLabel.RETRY:
            log.info("QA: retrying verification on operator request.")
            await self._run_verify(ctx)
            return

        if decision.label == HitlLabel.OVERRIDE:
            log.info("QA: human override — force-approving the story.")
            await ctx.send_message(QAFeedback(is_approved=True, feedback="Human override after QA failure."))
            return

        # Default: forward as a non-approved verdict so the developer can react.
        await ctx.send_message(QAFeedback(is_approved=False, feedback="QA failure handled by operator."))
