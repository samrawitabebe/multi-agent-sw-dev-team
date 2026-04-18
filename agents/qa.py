import textwrap

from agent_framework import Agent, Executor, WorkflowContext, handler
from agent_framework.openai import OpenAIChatClient

from config import openai_coder_client, repo
from models import DeploymentStatus, ExecutionResult, HitlDecision, HitlOption, HitlRequest, ReviewResult, WorkflowState
from sandbox import DockerSandbox, SandboxPlanner
from utils import (
    build_patch_context,
    get_prompt,
    get_workflow_state,
    log,
    set_workflow_state,
)


class QAEngineer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "QA")
        self.client = client
        planner = SandboxPlanner(client=openai_coder_client())
        self.sandbox = DockerSandbox(planner=planner)
        self.agent = Agent(
            name="QAEngineerAgent",
            instructions=get_prompt("qa-engineer-agent-instructions"),
            client=self.client,
        )

    @staticmethod
    def _build_snapshot(state: WorkflowState) -> dict[str, str]:
        """Merge committed codebase with the current patch into a full snapshot."""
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

        return textwrap.dedent(f"""
            Your job is to decide whether this story is ready to deploy.
            You have the code AND the real execution results — use both.

            Story: {story.title}
            Description: {story.description}
            Acceptance Criteria:
            {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}

            Code:
            {build_patch_context(artifact)}

            Execution Results:
            Tests passed: {execution.success}
            Exit code: {execution.exit_code}

            {execution.output}

            Approve if:
            - All acceptance criteria are met based on the code and execution output
            - Tests pass (or no test suite was detected and the code is clearly correct)
            - Smoke tests return 2xx status codes (or no server was detected)

            Reject if:
            - Tests failed with real errors (not just missing test files)
            - Smoke tests returned 4xx/5xx for endpoints required by the criteria
            - The code clearly does not implement a required criterion

            Do NOT reject for style issues, missing docstrings, or incomplete test
            coverage beyond what the acceptance criteria require.
            """).strip()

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

        # HITL gate — partial pass: tests ok but smoke tests failed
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
                        HitlOption(label="Retry", description="Send back to Developer to fix failing endpoints"),
                        HitlOption(label="Approve", description="Override — approve despite smoke failures"),
                        HitlOption(label="Reject", description="Reject and send back to Developer"),
                        HitlOption(label="Abort", description="Stop the workflow"),
                    ],
                )
            )
            return

        response = await self.agent.run(
            self._build_prompt(state, execution),
            options={
                "response_format": {"type": "json_schema", "schema": ReviewResult.model_json_schema()},
                "temperature": 0.1,
            },
        )

        if response.value:
            result: ReviewResult = (
                ReviewResult(**response.value) if isinstance(response.value, dict) else response.value
            )
            log.info(f"QA approved: {result.is_approved} — {result.feedback[:100]}")
            await ctx.send_message(result)
        else:
            log.error("QA: LLM returned no output.")
            await ctx.send_message(ReviewResult(is_approved=False, feedback="QA failed to produce a verdict."))

    @handler
    async def handle_hitl_decision(
        self, decision: HitlDecision, ctx: WorkflowContext[ReviewResult | DeploymentStatus]
    ) -> None:
        state = get_workflow_state(ctx)

        if decision.label == "Approve":
            log.info("QA: human overrode smoke failures — approving.")
            await ctx.send_message(
                ReviewResult(is_approved=True, feedback="Human override approved despite smoke test failures.")
            )
            return

        if decision.label == "Reject":
            execution = state.execution_result
            await ctx.send_message(
                ReviewResult(
                    is_approved=False,
                    feedback=f"Rejected at QA gate by human. Smoke: {execution.smoke_output if execution else 'N/A'}",
                )
            )
            return

        if decision.label == "Abort":
            log.warning("QA: workflow aborted by human at QA gate.")
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="ABORTED",
                    details="Workflow aborted by human at QA gate.",
                )
            )
            return

        # Retry — re-run LLM verdict with existing execution results
        log.info("QA: retrying LLM verdict after human review.")
        execution = state.execution_result
        if not execution:
            await ctx.send_message(ReviewResult(is_approved=False, feedback="QA: no execution result to retry from."))
            return

        response = await self.agent.run(
            self._build_prompt(state, execution),
            options={
                "response_format": {"type": "json_schema", "schema": ReviewResult.model_json_schema()},
                "temperature": 0.1,
            },
        )
        if response.value:
            result: ReviewResult = (
                ReviewResult(**response.value) if isinstance(response.value, dict) else response.value
            )
            log.info(f"QA approved: {result.is_approved} — {result.feedback[:100]}")
            await ctx.send_message(result)
        else:
            log.error("QA: LLM returned no output.")
            await ctx.send_message(ReviewResult(is_approved=False, feedback="QA failed to produce a verdict."))
