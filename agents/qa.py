from agent_framework import WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcExecutor
from agents.sandbox_planner import SandboxPlanner
from config import GITHUB_OWNER, GITHUB_TOKEN, repo
from github_repository import clone_repo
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
from sandbox import DockerSandbox
from utils.formatters import build_patch_context
from utils.logging import log
from utils.prompts import get_prompt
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

    @staticmethod
    def _build_snapshot(state: WorkflowState) -> dict[str, str]:
        snapshot = dict(repo.read_main_tree())
        patch = state.artifact.patch
        snapshot.update(patch.added)
        snapshot.update(patch.modified)
        for f in patch.deleted:
            snapshot.pop(f, None)
        return snapshot

    async def _fetch_main_tree(self) -> dict[str, str]:
        assert self._repo_name is not None and GITHUB_TOKEN, "QA: integrated mode requires repo_name and GITHUB_TOKEN"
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
        self, state: WorkflowState, ctx: WorkflowContext[QAFeedback | ReviewerFeedback | HitlRequest]
    ) -> dict[str, str] | None:
        if self._repo_name:
            log.info(f"QA: cloning merged main from {GITHUB_OWNER}/{self._repo_name}...")
            try:
                return await self._fetch_main_tree()
            except RuntimeError as e:
                log.error(str(e))
                await ctx.send_message(QAFeedback(is_approved=False, feedback=str(e)))
                return None

        if not state.artifact:
            log.error("QA: no artifact in state.")
            await ctx.send_message(QAFeedback(is_approved=False, feedback="QA: missing artifact in state."))
            return None
        return self._build_snapshot(state)

    @handler
    async def verify_tests(
        self,
        review: ReviewerFeedback,
        ctx: WorkflowContext[QAFeedback | ReviewerFeedback | HitlRequest],
    ) -> None:
        if not review.is_approved:
            log.info("QA: reviewer rejected — forwarding without sandboxing.")
            await ctx.send_message(review)
            return

        state = get_workflow_state(ctx)
        if not state.current_story:
            log.error("QA: no current story in state.")
            await ctx.send_message(QAFeedback(is_approved=False, feedback="QA: missing story in state."))
            return

        snapshot = await self._acquire_snapshot(state, ctx)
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

        server_failed_to_start = "SERVER_START_FAILED" in execution.smoke_output

        if execution.exit_code == 0 and server_failed_to_start:
            log.warning("QA: tests pass but server failed to boot — escalating to human.")
            await ctx.send_message(
                HitlRequest(
                    return_to="QA",
                    agent="QA",
                    reason="Tests passed but the server failed to boot — likely a runtime/import error not caught by tests.",
                    context={
                        "Story": state.current_story.title,
                        "Smoke output": execution.smoke_output[:500],
                    },
                    options=[
                        HitlOption(label=HitlLabel.RETRY, description="Send back to Developer to fix the boot failure"),
                        HitlOption(label=HitlLabel.APPROVE, description="Override — approve despite boot failure"),
                        HitlOption(label=HitlLabel.REJECT, description="Reject and send back to Developer"),
                        HitlOption(label=HitlLabel.ABORT, description="Stop the workflow"),
                    ],
                )
            )
            return

        await ctx.send_message(await self._run_verdict(state, execution))

    @handler
    async def handle_hitl_decision(
        self, decision: HitlDecision, ctx: WorkflowContext[QAFeedback | DeploymentStatus]
    ) -> None:
        state = get_workflow_state(ctx)
        story_title = state.current_story.title if state.current_story else "(unknown)"

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="QA"):
            return

        if decision.label == HitlLabel.APPROVE:
            log.info("QA: human overrode smoke failures — approving.")
            await ctx.send_message(
                QAFeedback(is_approved=True, feedback="Human override: approved despite smoke failures.")
            )
            return

        execution = state.execution_result
        smoke_tail = execution.smoke_output[-500:] if execution else "(no execution output)"

        if decision.label == HitlLabel.REJECT:
            await ctx.send_message(
                QAFeedback(is_approved=False, feedback=f"Rejected at QA gate by human.\nSmoke: {smoke_tail}")
            )
            return

        await ctx.send_message(
            QAFeedback(is_approved=False, feedback=f"QA retry: fix failing smoke endpoints.\n{smoke_tail}")
        )
