"""E2E graph tests — exercise the full SDLC routing topology with stub
executors that emit canned messages. No LLM, no GitHub, no Docker.

These tests pin the wiring in `build_sdlc_workflow`: that an approving cycle
reaches DevOps and finalises, and that reviewer/QA rejection cycles route
correctly back through Developer.
"""

import pytest
from agent_framework import Executor, WorkflowContext, handler

from agents.human_gate import HumanGate
from agents.orchestration import BacklogManager, End
from main import build_sdlc_workflow
from models import (
    Backlog,
    CodeIncrement,
    DeploymentStatus,
    HitlDecision,
    HitlOption,
    HitlRequest,
    PatchSet,
    QAFeedback,
    ReviewerFeedback,
    UserStory,
)
from utils.state import get_workflow_state, set_workflow_state


class StubDevOps(Executor):
    def __init__(self) -> None:
        super().__init__(id="DevOps")
        self.deploys = 0

    @handler
    async def configure(self, goal: str, ctx: WorkflowContext[str | DeploymentStatus | HitlRequest]) -> None:
        await ctx.send_message(goal)

    @handler
    async def deploy(self, _: QAFeedback, ctx: WorkflowContext[DeploymentStatus | QAFeedback | HitlRequest]) -> None:
        self.deploys += 1
        await ctx.send_message(DeploymentStatus(environment="local", status="SUCCESS", details="stub deploy ok"))

    @handler
    async def handle_hitl(self, _: HitlDecision, ctx: WorkflowContext[DeploymentStatus | QAFeedback]) -> None:
        return


class StubProductOwner(Executor):
    def __init__(self, backlog: Backlog) -> None:
        super().__init__(id="ProductOwner")
        self._backlog = backlog

    @handler
    async def gen(self, _: str, ctx: WorkflowContext[Backlog | HitlRequest | DeploymentStatus]) -> None:
        await ctx.send_message(self._backlog)

    @handler
    async def handle_hitl(
        self, _: HitlDecision, ctx: WorkflowContext[Backlog | HitlRequest | DeploymentStatus]
    ) -> None:
        pass


class StubDeveloper(Executor):
    """Mirrors the real Developer's three handlers so the framework's type
    validator and runtime dispatch both work correctly with the new model types."""

    def __init__(self) -> None:
        super().__init__(id="Developer")
        self.calls: list[tuple[str, str]] = []

    def _emit_increment(self, branch: str, call_count: int) -> CodeIncrement:
        return CodeIncrement(
            patch=PatchSet(added={"src/app.py": "print('ok')"}),
            branch=branch,
            pr_url=f"https://github.com/_/_/pull/{call_count}",
        )

    @handler
    async def develop_story(
        self,
        story: UserStory,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        state.current_story = story
        set_workflow_state(ctx, state)
        self.calls.append(("story", ""))
        await ctx.send_message(self._emit_increment(f"story-{story.issue_number or 0}-stub", len(self.calls)))

    @handler
    async def revise_from_reviewer(
        self,
        feedback: ReviewerFeedback,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        state.revision_count += 1
        set_workflow_state(ctx, state)

        if state.revision_count >= state.max_revisions:
            if not state.current_story:
                raise ValueError("StubDeveloper: no current story at max revisions.")
            await ctx.send_message(
                HitlRequest(
                    return_to="Developer",
                    agent="Developer",
                    reason=f"Max revisions ({state.max_revisions}) reached.",
                    context={
                        "Story": state.current_story.title,
                        "Last feedback": feedback.feedback,
                        "Revisions so far": str(state.revision_count),
                    },
                    options=[
                        HitlOption(label="Retry", description="Give the developer one more attempt"),
                        HitlOption(label="Skip", description="Skip this story"),
                        HitlOption(label="Abort", description="Stop the workflow"),
                    ],
                )
            )
            return

        self.calls.append(("review", "reviewer"))
        await ctx.send_message(self._emit_increment("story-1-stub", len(self.calls)))

    @handler
    async def fix_qa_bug(
        self,
        feedback: QAFeedback,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        state.bug_fix_count += 1
        state.revision_count = 0
        set_workflow_state(ctx, state)

        if state.bug_fix_count >= state.max_bug_fixes:
            if not state.current_story:
                raise ValueError("StubDeveloper: no current story at max bug fixes.")
            await ctx.send_message(
                HitlRequest(
                    return_to="Developer",
                    agent="Developer",
                    reason=f"Max bug fixes ({state.max_bug_fixes}) reached.",
                    context={
                        "Story": state.current_story.title,
                        "Last QA feedback": feedback.feedback,
                        "Bug fix attempts": str(state.bug_fix_count),
                    },
                    options=[
                        HitlOption(label="Retry", description="Give the developer one more attempt"),
                        HitlOption(label="Skip", description="Skip this story"),
                        HitlOption(label="Abort", description="Stop the workflow"),
                    ],
                )
            )
            return

        self.calls.append(("review", "qa"))
        await ctx.send_message(self._emit_increment(f"bugfix-1-{state.bug_fix_count}-stub", len(self.calls)))

    @handler
    async def handle_hitl(self, _: HitlDecision, ctx: WorkflowContext[CodeIncrement | DeploymentStatus]) -> None:
        pass


class StubReviewer(Executor):
    def __init__(self, reject_first: int = 0) -> None:
        super().__init__(id="Reviewer")
        self._reject_first = reject_first
        self.calls = 0

    @handler
    async def review(
        self, _: CodeIncrement, ctx: WorkflowContext[ReviewerFeedback | DeploymentStatus | HitlRequest]
    ) -> None:
        self.calls += 1
        if self.calls <= self._reject_first:
            await ctx.send_message(ReviewerFeedback(is_approved=False, feedback="stub: please revise"))
            return
        await ctx.send_message(ReviewerFeedback(is_approved=True, feedback="stub approve"))

    @handler
    async def handle_hitl(self, _: HitlDecision, ctx: WorkflowContext[ReviewerFeedback | DeploymentStatus]) -> None:
        pass


class StubQA(Executor):
    def __init__(self, reject_first: int = 0) -> None:
        super().__init__(id="QA")
        self._reject_first = reject_first
        self.calls = 0

    @handler
    async def verify(
        self,
        review: ReviewerFeedback,
        ctx: WorkflowContext[QAFeedback | ReviewerFeedback | HitlRequest],
    ) -> None:
        self.calls += 1
        if not review.is_approved:
            await ctx.send_message(review)
            return
        if self.calls <= self._reject_first:
            await ctx.send_message(QAFeedback(is_approved=False, feedback="stub qa: bug found"))
            return
        await ctx.send_message(QAFeedback(is_approved=True, feedback="stub qa pass"))

    @handler
    async def handle_hitl(self, _: HitlDecision, ctx: WorkflowContext[QAFeedback | DeploymentStatus]) -> None:
        pass


def _one_story_backlog() -> Backlog:
    return Backlog(
        stories=[
            UserStory(
                title="Ping Route",
                description="Add /ping endpoint",
                acceptance_criteria=["Returns 200 on /ping"],
                issue_number=1,
            )
        ]
    )


async def _run_to_completion(workflow) -> list:
    completions = []
    async for event in workflow.run("kickoff goal", stream=True):
        if event.type == "executor_completed":
            completions.append(event.executor_id)
        elif event.type == "request_info":
            raise AssertionError(f"Unexpected HITL pause: {event.data!r}")
    return completions


@pytest.mark.integration
@pytest.mark.asyncio
async def test_e2e_approve_and_deploy_run() -> None:
    """Happy path: DevOps → PO → Manager → Dev → Reviewer (approve) →
    QA (approve) → DevOps (deploy) → Manager (COMPLETE) → End."""
    devops = StubDevOps()
    po = StubProductOwner(_one_story_backlog())
    manager = BacklogManager()
    developer = StubDeveloper()
    reviewer = StubReviewer(reject_first=0)
    qa = StubQA()
    human_gate = HumanGate()
    end = End()

    workflow = build_sdlc_workflow(
        devops=devops,
        product_owner=po,
        manager=manager,
        developer=developer,
        reviewer=reviewer,
        qa=qa,
        human_gate=human_gate,
        end=end,
    )
    completions = await _run_to_completion(workflow)

    for expected in ("DevOps", "ProductOwner", "BacklogManager", "Developer", "Reviewer", "QA", "end"):
        assert expected in completions, f"Expected '{expected}' to run; got {completions!r}"

    assert developer.calls == [("story", "")], f"Got {developer.calls!r}"
    assert reviewer.calls == 1
    assert qa.calls == 1
    assert devops.deploys == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_e2e_reviewer_rejection_cycle() -> None:
    """Reviewer rejects once, developer revises, reviewer approves,
    QA approves, DevOps deploys."""
    devops = StubDevOps()
    po = StubProductOwner(_one_story_backlog())
    manager = BacklogManager()
    developer = StubDeveloper()
    reviewer = StubReviewer(reject_first=1)
    qa = StubQA()
    human_gate = HumanGate()
    end = End()

    workflow = build_sdlc_workflow(
        devops=devops,
        product_owner=po,
        manager=manager,
        developer=developer,
        reviewer=reviewer,
        qa=qa,
        human_gate=human_gate,
        end=end,
    )
    completions = await _run_to_completion(workflow)

    assert developer.calls == [("story", ""), ("review", "reviewer")], f"Got {developer.calls!r}"
    assert reviewer.calls == 2
    assert qa.calls == 1
    assert devops.deploys == 1
    assert "end" in completions


@pytest.mark.integration
@pytest.mark.asyncio
async def test_e2e_qa_rejection_cycle() -> None:
    """Reviewer approves, QA rejects, developer fixes (new branch),
    reviewer approves again, QA approves, DevOps deploys."""
    devops = StubDevOps()
    po = StubProductOwner(_one_story_backlog())
    manager = BacklogManager()
    developer = StubDeveloper()
    reviewer = StubReviewer(reject_first=0)
    qa = StubQA(reject_first=1)
    human_gate = HumanGate()
    end = End()

    workflow = build_sdlc_workflow(
        devops=devops,
        product_owner=po,
        manager=manager,
        developer=developer,
        reviewer=reviewer,
        qa=qa,
        human_gate=human_gate,
        end=end,
    )
    completions = await _run_to_completion(workflow)

    assert developer.calls == [("story", ""), ("review", "qa")], f"Got {developer.calls!r}"
    assert reviewer.calls == 2
    assert qa.calls == 2
    assert devops.deploys == 1
    assert "end" in completions


@pytest.mark.integration
@pytest.mark.asyncio
async def test_e2e_max_revisions_triggers_hitl() -> None:
    """Reviewer rejects max_revisions (3) times — Developer emits HitlRequest
    on the third rejection and the workflow pauses at HumanGate."""
    devops = StubDevOps()
    po = StubProductOwner(_one_story_backlog())
    manager = BacklogManager()
    developer = StubDeveloper()
    reviewer = StubReviewer(reject_first=3)
    qa = StubQA()
    human_gate = HumanGate()
    end = End()

    workflow = build_sdlc_workflow(
        devops=devops,
        product_owner=po,
        manager=manager,
        developer=developer,
        reviewer=reviewer,
        qa=qa,
        human_gate=human_gate,
        end=end,
    )

    hitl_request: HitlRequest | None = None
    async for event in workflow.run("kickoff goal", stream=True):
        if event.type == "request_info":
            hitl_request = event.data
            break

    assert hitl_request is not None, "Workflow should have paused at HumanGate after max revisions."
    assert isinstance(hitl_request, HitlRequest)
    assert hitl_request.return_to == "Developer"
    assert hitl_request.agent == "Developer"
    # story call + 2 completed revisions; 3rd revision hit max and returned early
    assert developer.calls == [("story", ""), ("review", "reviewer"), ("review", "reviewer")], (
        f"Got {developer.calls!r}"
    )
    assert reviewer.calls == 3
    assert qa.calls == 0
    assert devops.deploys == 0


@pytest.mark.integration
@pytest.mark.asyncio
async def test_e2e_max_bug_fixes_triggers_hitl() -> None:
    """QA rejects max_bug_fixes (3) times in a row — Developer emits a
    HitlRequest on the third QA rejection and the workflow pauses at
    HumanGate. Mirrors test_e2e_max_revisions_triggers_hitl but for the
    post-merge bug-fix path rather than the pre-merge revision path."""
    devops = StubDevOps()
    po = StubProductOwner(_one_story_backlog())
    manager = BacklogManager()
    developer = StubDeveloper()
    reviewer = StubReviewer(reject_first=0)
    qa = StubQA(reject_first=3)
    human_gate = HumanGate()
    end = End()

    workflow = build_sdlc_workflow(
        devops=devops,
        product_owner=po,
        manager=manager,
        developer=developer,
        reviewer=reviewer,
        qa=qa,
        human_gate=human_gate,
        end=end,
    )

    hitl_request: HitlRequest | None = None
    async for event in workflow.run("kickoff goal", stream=True):
        if event.type == "request_info":
            hitl_request = event.data
            break

    assert hitl_request is not None, "Workflow should have paused at HumanGate after max bug fixes."
    assert isinstance(hitl_request, HitlRequest)
    assert hitl_request.return_to == "Developer"
    assert hitl_request.agent == "Developer"
    assert "bug fix" in hitl_request.reason.lower(), (
        f"HitlRequest.reason should reference bug fixes, got: {hitl_request.reason!r}"
    )
    # story call + 2 completed bugfix attempts; 3rd bugfix hit max and returned early.
    # Each bugfix entry comes from StubDeveloper.fix_qa_bug appending ("review", "qa").
    assert developer.calls == [("story", ""), ("review", "qa"), ("review", "qa")], f"Got {developer.calls!r}"
    # Reviewer approved all 3 patches (story + 2 bugfix attempts) before each one
    # reached QA; the 3rd bugfix never made it to reviewer because Developer escalated.
    assert reviewer.calls == 3
    assert qa.calls == 3
    assert devops.deploys == 0
