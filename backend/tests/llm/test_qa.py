import pytest
from agent_framework import Executor, WorkflowBuilder, WorkflowContext, handler

from agents.qa import QAEngineer
from agents.sandbox_planner import SandboxPlanner
from config import CODER_MODEL, openai_client
from models import CodeIncrement, PatchSet, ReviewResult, UserStory, WorkflowState
from tests.constants import DEFAULT_REPO_NAME
from utils.state import set_workflow_state


@pytest.mark.llm
@pytest.mark.asyncio
async def test_qa_forwards_rejected_review_without_sandbox():
    client = openai_client()
    planner = SandboxPlanner(client=client)
    qa = QAEngineer(client=client, planner=planner)

    review = ReviewResult(is_approved=False, feedback="Not ready")

    builder = WorkflowBuilder(start_executor=qa)
    workflow = builder.build()

    found_output = False
    async for event in workflow.run(review, stream=True):
        if event.type != "executor_completed":
            continue

        payloads = event.data if isinstance(event.data, list) else [event.data]
        if any(isinstance(item, ReviewResult) and item.feedback == "Not ready" for item in payloads):
            found_output = True
            break

    assert found_output, "QA should forward a rejected ReviewResult without sandbox execution."


class _StatePrimer(Executor):
    """Seed WorkflowState with a story + artifact, then forward an approving
    ReviewResult so QA's verify_tests handler enters the sandbox path."""

    def __init__(self, story: UserStory, code: CodeIncrement) -> None:
        super().__init__(id="StatePrimer")
        self._story = story
        self._code = code

    @handler
    async def start(self, _: str, ctx: WorkflowContext[ReviewResult]) -> None:
        set_workflow_state(ctx, WorkflowState(current_story=self._story, artifact=self._code))
        await ctx.send_message(ReviewResult(is_approved=True, feedback="Reviewer approved (test fixture)."))


@pytest.mark.llm
# @pytest.mark.skip(
#     "Comment out this line to run the test against the real GitHub API. "
#     "Requires GITHUB_TOKEN, a 'main' branch with code in the test repo, and Docker."
# )
@pytest.mark.asyncio
async def test_qa_sandboxes_main_branch_via_clone():
    """Integrated QA: clone the merged main from GitHub, run the sandbox,
    and emit a ReviewResult based on the real execution output."""
    repo_name = DEFAULT_REPO_NAME

    story = UserStory(
        title="Ping Route",
        description="GET /ping returns {'status': 'ok'}",
        acceptance_criteria=["GET /ping returns 200", "Response body is {'status': 'ok'}"],
        issue_number=1,
    )
    code = CodeIncrement(
        patch=PatchSet(),
        branch="main",
        pr_url=f"https://github.com/_/{repo_name}/pull/0",
    )

    client = openai_client(model=CODER_MODEL)
    planner = SandboxPlanner(client=client)
    qa = QAEngineer(client=client, planner=planner, repo_name=repo_name)

    primer = _StatePrimer(story=story, code=code)
    workflow = WorkflowBuilder(start_executor=primer).add_edge(primer, qa).build()

    result: ReviewResult | None = None
    async for event in workflow.run("kickoff", stream=True):
        if event.type == "executor_completed":
            payloads = event.data if isinstance(event.data, list) else [event.data]
            for item in payloads:
                if isinstance(item, ReviewResult):
                    result = item
                    break

    assert result is not None, "QA should emit a ReviewResult after running the sandbox."
    assert isinstance(result.is_approved, bool), "is_approved must be a boolean."
    assert result.feedback, "ReviewResult must include feedback."

    # The handler emits these stubs when context is missing or the LLM bails.
    # Either means the integrated path didn't actually run.
    assert result.feedback != "QA: missing context in state.", (
        "QA aborted before sandboxing — state.current_story was likely missing."
    )
    assert result.feedback != "QA failed to produce a verdict.", (
        "QA fallback fired — the LLM produced no parseable verdict."
    )
