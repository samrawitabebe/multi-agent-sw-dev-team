import asyncio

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
    HitlTextBlock,
    ReviewerFeedback,
    UserStory,
    kv_block,
)
from prompts import get_prompt
from repos.github import GithubRepository
from utils.formatters import build_patch_context, format_acceptance_criteria, format_codebase
from utils.llm_output import last_assistant_json
from utils.logging import log
from utils.state import get_workflow_state, set_workflow_state

CI_WORKFLOW_FILE = "ci.yml"


class Reviewer(SdlcExecutor, HitlMixin):
    def __init__(
        self,
        client: OpenAIChatCompletionClient,
        memory: ProjectMemory,
        repo_name: str | None = None,
        id: str | None = None,
    ):
        self._repo_name = repo_name
        if repo_name and GITHUB_OWNER:
            self._github = GithubRepository(GITHUB_OWNER, repo_name, role="reviewer")
        else:
            self._github = None
        super().__init__(client=client, memory=memory, id=id)

    def _agent_name(self) -> str:
        return "ReviewerAgent"

    def _instructions(self) -> str:
        git_instructions = (
            get_prompt("reviewer-git-instructions", variables={"owner": GITHUB_OWNER, "repo_name": self._repo_name})
            if self._repo_name
            else ""
        )
        return get_prompt(
            "reviewer-agent-instructions",
            variables={"git_instructions": git_instructions},
        )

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
        # Up to 3 attempts for the same transient reasons covered in
        # Developer._run_agent: structured-output dropout and upstream 500s.
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            try:
                response = await self.agent.run(prompt, options={"temperature": 0.1})
                text = last_assistant_json(response, required_keys=("is_approved", "feedback"))
                if text:
                    try:
                        return ReviewerFeedback.model_validate_json(text)
                    except ValidationError as e:
                        log.warning(f"Reviewer: attempt {attempt}/3 parse failed ({e}); retrying.")
                else:
                    log.warning(f"Reviewer: attempt {attempt}/3 returned no JSON; retrying.")
            except Exception as e:
                last_exc = e
                log.warning(
                    f"Reviewer: attempt {attempt}/3 raised ({type(e).__name__}: {e!s:.200}); retrying after delay."
                )
            if attempt < 3:
                await asyncio.sleep(2 * attempt)
        if last_exc:
            log.error(f"Reviewer: all 3 attempts failed; last error: {type(last_exc).__name__}")
        else:
            log.error("Reviewer: all 3 attempts produced no parseable JSON.")
        return None

    async def _run_integrated(self, story: UserStory, artifact: CodeIncrement) -> ReviewerFeedback | None:
        """Always do a code review. Always check CI. Combine both signals into
        one ReviewerFeedback so the dev gets every issue in a single rejection
        rather than fixing CI and code quality across separate revisions.
        Merge happens here (orchestrator-side) only when both gates are green."""
        if not artifact.pr_number:
            log.error(f"Reviewer: integrated mode requires a PR number (got pr_url={artifact.pr_url!r}).")
            return None
        if not artifact.branch:
            log.error("Reviewer: integrated mode requires a branch on the artifact.")
            return None

        review = await self._review_code(story, artifact)
        conclusion, run_id, run_url = await self._check_ci_status(artifact.branch)

        if conclusion == "success" and review is not None and review.is_approved:
            await self._merge_pr(artifact.pr_number)
            return review

        # Combine whatever rejection signals we have into one feedback paragraph.
        parts: list[str] = []
        if conclusion is None:
            parts.append(
                f"CI ({CI_WORKFLOW_FILE}) did not complete on branch '{artifact.branch}' within the "
                "polling window. Cannot merge until tests run; investigate Actions and rerun."
            )
        elif conclusion != "success":
            log.warning(f"Reviewer: CI red ({conclusion}) on '{artifact.branch}' — running LLM diagnosis.")
            diagnosis = await self._diagnose_ci_failure(story, artifact, conclusion, run_id, run_url)
            parts.append(f"CI failure:\n{diagnosis.feedback}")

        if review is None:
            parts.append("Code review: reviewer LLM produced no parseable output.")
        elif not review.is_approved:
            parts.append(f"Code review:\n{review.feedback}")

        feedback = "\n\n".join(parts) if parts else "Reviewer rejected the PR."
        return ReviewerFeedback(is_approved=False, feedback=feedback)

    async def _review_code(self, story: UserStory, artifact: CodeIncrement) -> ReviewerFeedback | None:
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
        last_exc: Exception | None = None
        async with self.agent:
            for attempt in range(1, 4):
                try:
                    response = await self.agent.run(prompt, session=AgentSession())
                    text = last_assistant_json(response, required_keys=("is_approved", "feedback"))
                    if text:
                        try:
                            return ReviewerFeedback.model_validate_json(text)
                        except ValidationError as e:
                            log.warning(f"Reviewer: code-review attempt {attempt}/3 parse failed ({e}); retrying.")
                    else:
                        log.warning(f"Reviewer: code-review attempt {attempt}/3 returned no JSON; retrying.")
                except Exception as e:
                    last_exc = e
                    log.warning(
                        f"Reviewer: code-review attempt {attempt}/3 raised "
                        f"({type(e).__name__}: {e!s:.200}); retrying after delay."
                    )
                if attempt < 3:
                    await asyncio.sleep(2 * attempt)
        if last_exc:
            log.error(f"Reviewer: code-review all 3 attempts failed; last error: {type(last_exc).__name__}")
        else:
            log.error("Reviewer: code-review all 3 attempts produced no parseable JSON.")
        return None

    async def _merge_pr(self, pr_number: int) -> None:
        assert self._github is not None
        try:
            async with self._github as gh:
                await gh.merge_pull_request(pr_number)
            log.info(f"Reviewer: merged PR #{pr_number}.")
        except Exception as e:
            log.error(f"Reviewer: merge_pull_request failed: {e}")

    async def _check_ci_status(self, branch: str | None) -> tuple[str | None, int | None, str]:
        assert self._github is not None
        log.info(f"Reviewer: waiting for {CI_WORKFLOW_FILE} on branch {branch!r}...")
        async with self._github as gh:
            conclusion, run_id = await gh.wait_for_pr_workflow_run(CI_WORKFLOW_FILE, branch or "")
        run_url = f"https://github.com/{GITHUB_OWNER}/{self._repo_name}/actions/runs/{run_id}" if run_id else ""
        return conclusion, run_id, run_url

    async def _diagnose_ci_failure(
        self,
        story: UserStory,
        artifact: CodeIncrement,
        conclusion: str,
        run_id: int | None,
        run_url: str,
    ) -> ReviewerFeedback:
        """Hand the failed-CI investigation to the reviewer LLM with its MCP
        tools. The prompt instructs the LLM to call list_workflow_jobs +
        get_job_logs as needed and return a single actionable feedback
        paragraph."""
        prompt = get_prompt(
            "reviewer-diagnose-ci-failure",
            variables={
                "owner": GITHUB_OWNER,
                "repo_name": self._repo_name,
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                "patch_manifest": build_patch_context(artifact, manifest_only=True),
                "conclusion": conclusion,
                "run_id": str(run_id) if run_id is not None else "(unknown)",
                "run_url": run_url,
            },
        )
        async with self.agent:
            response = await self.agent.run(prompt, session=AgentSession())

        text = last_assistant_json(response, required_keys=("is_approved", "feedback"))
        if not text:
            return ReviewerFeedback(
                is_approved=False,
                feedback=f"CI failed ('{conclusion}') and diagnosis produced no JSON. Logs: {run_url}",
            )
        try:
            parsed = ReviewerFeedback.model_validate_json(text)
        except ValidationError as e:
            log.error(f"Reviewer: could not parse CI diagnosis ReviewerFeedback: {e}")
            return ReviewerFeedback(
                is_approved=False,
                feedback=f"CI failed ('{conclusion}'). Diagnosis parse error: {e}. Logs: {run_url}",
            )
        # CI red is the merge gate — never approve regardless of LLM output.
        return ReviewerFeedback(is_approved=False, feedback=parsed.feedback)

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

        try:
            if self._repo_name:
                result = await self._run_integrated(state.current_story, code)
            else:
                result = await self._run_local(state.current_story, code)
        except Exception as e:
            await self._emit_failure_hitl(
                ctx,
                agent_name="Reviewer",
                return_to="Reviewer",
                story_title=state.current_story.title,
                exc=e,
            )
            return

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
                    blocks=[
                        kv_block(
                            {
                                "Story": state.current_story.title,
                                "Revisions so far": str(state.revision_count),
                            }
                        ),
                        HitlTextBlock(title="Reviewer feedback", body=result.feedback),
                    ],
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
        self, decision: HitlDecision, ctx: WorkflowContext[ReviewerFeedback | DeploymentStatus | HitlRequest]
    ) -> None:
        state = get_workflow_state(ctx)
        story_title = state.current_story.title if state.current_story else "(unknown)"

        original_feedback = state.pending_reviewer_feedback
        state.pending_reviewer_feedback = None
        set_workflow_state(ctx, state)

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="Reviewer"):
            return

        if decision.label == HitlLabel.RETRY and state.artifact:
            log.info("Reviewer: retrying review on operator request.")
            await self.review_code(state.artifact, ctx)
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
