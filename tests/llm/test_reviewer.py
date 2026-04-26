import json
from typing import Any

import pytest
from agent_framework import Executor, WorkflowBuilder, WorkflowContext, handler

from agents.reviewer import Reviewer
from config import CODER_MODEL, GITHUB_OWNER, openai_client
from memory import ProjectMemory
from models import CodeIncrement, PatchSet, ReviewResult, UserStory, WorkflowState
from tests.constants import DEFAULT_REPO_NAME, REVIEWER_PROJECT_NAME
from utils.state import set_workflow_state


def _unwrap_mcp(result: Any) -> Any:
    """Normalize an MCP tool result to plain Python (dict / list / str).

    The github MCP returns results as a list of `TextContent(text=<json>)`
    blocks. Single calls may also return one block, a dict, or a JSON string.
    """
    if isinstance(result, list):
        # list of TextContent blocks → concatenate their .text and parse
        texts = [getattr(item, "text", item) for item in result]
        if all(isinstance(t, str) for t in texts):
            joined = "".join(texts)
            try:
                return json.loads(joined)
            except json.JSONDecodeError:
                return joined
        return result
    if hasattr(result, "text"):
        try:
            return json.loads(result.text)
        except (json.JSONDecodeError, TypeError):
            return result.text
    if isinstance(result, str):
        try:
            return json.loads(result)
        except json.JSONDecodeError:
            return result
    return result


@pytest.mark.llm
@pytest.mark.asyncio
async def test_reviewer_returns_review_result_when_story_context_missing():
    client = openai_client()
    memory = ProjectMemory(project_name=REVIEWER_PROJECT_NAME)
    reviewer = Reviewer(client=client, memory=memory)

    code = CodeIncrement(patch=PatchSet())

    builder = WorkflowBuilder(start_executor=reviewer)
    workflow = builder.build()

    found_output = False
    async for event in workflow.run(code, stream=True):
        if event.type != "executor_completed":
            continue

        payloads = event.data if isinstance(event.data, list) else [event.data]
        if any(isinstance(item, ReviewResult) for item in payloads):
            found_output = True
            break

    assert found_output, "Reviewer should emit a ReviewResult even when story context is missing."


class _StatePrimer(Executor):
    """Seed WorkflowState with a story, then forward a CodeIncrement to the next executor.
    The purpose is to test agents that read `state.current_story` without running upstream agents.
    """

    def __init__(self, story: UserStory, code: CodeIncrement) -> None:
        super().__init__(id="StatePrimer")
        self._story = story
        self._code = code

    @handler
    async def start(self, _: str, ctx: WorkflowContext[CodeIncrement]) -> None:
        set_workflow_state(ctx, WorkflowState(current_story=self._story, artifact=self._code))
        await ctx.send_message(self._code)


async def _open_pr_or_skip(repo_name: str) -> tuple[int, str]:
    from tools.mcp_tools import github_mcp_tool

    async with github_mcp_tool("reviewer") as tool:
        raw = await tool.call_tool(
            "list_pull_requests",
            owner=GITHUB_OWNER,
            repo=repo_name,
            state="open",
            perPage=1,
        )
    prs = _unwrap_mcp(raw)
    if not prs:
        pytest.skip(f"No open PRs in {GITHUB_OWNER}/{repo_name} to review.")
    pr = prs[0] if isinstance(prs, list) else prs
    pr_number = pr.get("number")
    pr_url = pr.get("html_url") or pr.get("url")
    assert pr_number, f"Expected a PR number, got {pr!r}"
    print(f"Found PR #{pr_number}: {pr_url}")
    return pr_number, pr_url


async def _run_reviewer(story: UserStory, pr_number: int, pr_url: str, repo_name: str) -> ReviewResult | None:
    code = CodeIncrement(patch=PatchSet(), branch="test-branch", pr_url=pr_url)
    assert code.pr_number == pr_number

    client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=REVIEWER_PROJECT_NAME)
    reviewer = Reviewer(client=client, memory=memory, repo_name=repo_name)

    primer = _StatePrimer(story=story, code=code)
    workflow = WorkflowBuilder(start_executor=primer).add_edge(primer, reviewer).build()

    result: ReviewResult | None = None
    async for event in workflow.run("kickoff", stream=True):
        if event.type == "tool_call":
            print(f"🔧 {event.tool_name}({event.arguments})")
        elif event.type == "tool_result":
            print(f"↩  {event.tool_name}: {str(event.result)[:200]}")
        elif event.type == "executor_completed":
            payloads = event.data if isinstance(event.data, list) else [event.data]
            for item in payloads:
                if isinstance(item, ReviewResult):
                    result = item
                    break
    return result


async def _fetch_pr(repo_name: str, pr_number: int) -> dict:
    from tools.mcp_tools import github_mcp_tool

    async with github_mcp_tool("reviewer") as tool:
        raw = await tool.call_tool(
            "pull_request_read",
            method="get",
            owner=GITHUB_OWNER,
            repo=repo_name,
            pullNumber=pr_number,
        )
    return _unwrap_mcp(raw)


async def _fetch_reviews(repo_name: str, pr_number: int) -> list[dict]:
    from tools.mcp_tools import github_mcp_tool

    async with github_mcp_tool("reviewer") as tool:
        raw = await tool.call_tool(
            "pull_request_read",
            method="get_reviews",
            owner=GITHUB_OWNER,
            repo=repo_name,
            pullNumber=pr_number,
        )
    return _unwrap_mcp(raw) or []


def _assert_real_review(result: ReviewResult | None) -> ReviewResult:
    assert result is not None, "Reviewer should produce a ReviewResult."
    assert isinstance(result.is_approved, bool), "is_approved must be a boolean."
    assert result.feedback, "ReviewResult must include feedback."
    assert result.feedback != "Reviewer failed to evaluate code.", (
        "Reviewer fallback fired — the LLM produced no parseable ReviewResult."
    )
    return result


@pytest.mark.llm
@pytest.mark.asyncio
async def test_reviewer_requests_changes_when_criteria_mismatch():
    """A story whose criteria the PR clearly doesn't satisfy — reviewer must
    request changes, post a REQUEST_CHANGES review, and NOT merge the PR."""
    repo_name = DEFAULT_REPO_NAME
    pr_number, pr_url = await _open_pr_or_skip(repo_name)

    # Acceptance criteria deliberately unrelated to the existing PR's diff.
    story = UserStory(
        title="User Authentication",
        description="Add email/password login that returns a JWT.",
        acceptance_criteria=[
            "POST /auth/login accepts email and password and returns a JWT",
            "GET /auth/me returns the current authenticated user",
        ],
        issue_number=99,
    )

    result = _assert_real_review(await _run_reviewer(story, pr_number, pr_url, repo_name))
    assert result.is_approved is False, (
        f"Reviewer should reject when the PR doesn't implement the criteria; "
        f"got is_approved=True with feedback: {result.feedback!r}"
    )

    pr = await _fetch_pr(repo_name, pr_number)
    assert pr.get("merged") is not True, "PR must NOT be merged after a rejection."
    assert pr.get("state") == "open", "PR must remain open after a rejection."

    # GitHub forbids APPROVE / REQUEST_CHANGES on your own PR, so the reviewer
    # always posts event="COMMENT" — verdict lives in the body and merge state.
    reviews = await _fetch_reviews(repo_name, pr_number)
    assert reviews, f"Expected at least one review posted on PR #{pr_number}."


@pytest.mark.llm
@pytest.mark.asyncio
async def test_reviewer_approves_and_merges_when_criteria_match():
    """A story whose criteria match the PR's diff — reviewer approves and
    merges the PR, posting a COMMENT review (APPROVE is forbidden by GitHub
    on your own PR, so we use COMMENT as the approval surface)."""
    repo_name = DEFAULT_REPO_NAME
    pr_number, pr_url = await _open_pr_or_skip(repo_name)

    story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["GET /ping returns 200", "Response body is {'status': 'ok'}"],
        issue_number=1,
    )

    result = _assert_real_review(await _run_reviewer(story, pr_number, pr_url, repo_name))
    assert result.is_approved is True, (
        f"Reviewer should approve when criteria are satisfied; got is_approved=False with feedback: {result.feedback!r}"
    )

    pr = await _fetch_pr(repo_name, pr_number)
    assert pr.get("merged") is True, f"PR #{pr_number} should be merged after approval."
