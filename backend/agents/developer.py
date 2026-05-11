import asyncio
import re
from typing import Any

from agent_framework import AgentSession, ChatOptions, WorkflowContext, handler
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
    QAFeedback,
    ReviewerFeedback,
    UserStory,
    WorkflowState,
    kv_block,
)
from prompts import get_prompt
from utils.formatters import build_patch_context, format_acceptance_criteria, format_codebase
from utils.llm_output import last_assistant_json
from utils.logging import log
from utils.patches import merge_patches
from utils.state import get_workflow_state, set_workflow_state


class Developer(SdlcExecutor, HitlMixin):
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
        return "DeveloperAgent"

    def _instructions(self) -> str:
        git_instructions = (
            get_prompt("developer-git-instructions", variables={"owner": GITHUB_OWNER, "repo_name": self._repo_name})
            if self._repo_name
            else ""
        )
        patch_content_rule = get_prompt(
            "developer-patch-content-integrated" if self._repo_name else "developer-patch-content-local"
        )
        return get_prompt(
            "developer-agent-instructions",
            variables={"git_instructions": git_instructions, "patch_content_rule": patch_content_rule},
        )

    def _tools(self) -> list | None:
        if not self._repo_name:
            return None
        from tools.mcp_tools import github_mcp_tool

        return [github_mcp_tool("developer")]

    def _guidance_section(self, state: WorkflowState) -> str:
        return f"\nHuman Guidance:\n{state.human_guidance}\n" if state.human_guidance else ""

    def _codebase_section(self) -> str:
        if self._repo_name:
            return ""
        tree = repo.read_main_tree()
        if not tree:
            return ""
        return f"Existing Codebase (for reference only — do NOT copy unchanged files):\n{format_codebase(tree)}"

    @staticmethod
    def _qa_history_section(state: WorkflowState) -> str:
        history = state.qa_feedback_history[:-1]
        if not history:
            return ""
        items = "\n".join(f"- {h}" for h in history)
        return f"\nPrior QA failures on this story (already addressed in earlier attempts — do not regress):\n{items}\n"

    @staticmethod
    def _execution_output_section(state: WorkflowState) -> str:
        execution = state.execution_result
        if not execution:
            return ""
        return f"\nRaw sandbox output (the actual signal QA reacted to — read this before assuming what failed):\n{execution.output}\n"

    def _git_steps_section(self, branch: str, *, previous_pr_url: str | None = None) -> str:
        if not self._repo_name:
            return ""
        if previous_pr_url:
            return get_prompt(
                "developer-git-steps-revision",
                variables={
                    "owner": GITHUB_OWNER,
                    "repo_name": self._repo_name,
                    "branch": branch,
                    "previous_pr_url": previous_pr_url,
                },
            )
        return get_prompt(
            "developer-git-steps",
            variables={"owner": GITHUB_OWNER, "repo_name": self._repo_name, "branch": branch},
        )

    @staticmethod
    def _slugify(title: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")

    def _story_branch(self, story: UserStory) -> str:
        return f"story-{story.issue_number or 0}-{self._slugify(story.title)}"

    def _bugfix_branch(self, story: UserStory, attempt: int) -> str:
        return f"bugfix-{story.issue_number or 0}-{attempt}-{self._slugify(story.title)}"

    def _resolve_story_branch(self, story: UserStory) -> str | None:
        return self._story_branch(story) if self._repo_name else None

    def _resolve_bugfix_branch(self, story: UserStory, attempt: int) -> str | None:
        return self._bugfix_branch(story, attempt) if self._repo_name else None

    def _build_new_story_prompt(self, story: UserStory, state: WorkflowState, branch: str) -> str:
        return get_prompt(
            "developer-implement-story",
            variables={
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                "guidance_section": self._guidance_section(state),
                "codebase_section": self._codebase_section(),
                "git_steps_section": self._git_steps_section(branch),
            },
        )

    async def _build_revise_prompt(self, feedback: ReviewerFeedback, state: WorkflowState, branch: str) -> str:
        story = state.current_story
        artifact = state.artifact
        if not story:
            raise ValueError("Developer: revision requested but no current story in state.")
        if not artifact:
            raise ValueError("Developer: revision requested but no artifact in state.")
        # In integrated mode the agent has GitHub MCP tools — instruct it to
        # fetch inline review comments from the PR itself before writing code,
        # so it can reason about specific line-level feedback rather than just
        # the reviewer's summary.
        fetch_comments_instruction = (
            f"Before writing any code, use your tools to fetch the inline review "
            f"comments on PR #{artifact.pr_number} and address each one specifically."
            if self._repo_name and artifact.pr_number
            else ""
        )
        return get_prompt(
            "developer-revise-story",
            variables={
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                "feedback": feedback.feedback,
                "guidance_section": self._guidance_section(state),
                "previous_code": build_patch_context(artifact, manifest_only=bool(self._repo_name)),
                "codebase_section": self._codebase_section(),
                "git_steps_section": self._git_steps_section(branch, previous_pr_url=artifact.pr_url),
                "fetch_comments_instruction": fetch_comments_instruction,
            },
        )

    def _build_bugfix_prompt(self, feedback: QAFeedback, state: WorkflowState, branch: str) -> str:
        story = state.current_story
        artifact = state.artifact
        if not story:
            raise ValueError("Developer: bug fix requested but no current story in state.")
        if not artifact:
            raise ValueError("Developer: bug fix requested but no artifact in state.")
        return get_prompt(
            "developer-fix-bug",
            variables={
                "title": story.title,
                "description": story.description,
                "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                "feedback": feedback.feedback,
                "qa_history_section": self._qa_history_section(state),
                "execution_output_section": self._execution_output_section(state),
                "guidance_section": self._guidance_section(state),
                "previous_code": build_patch_context(artifact, manifest_only=bool(self._repo_name)),
                "codebase_section": self._codebase_section(),
                "git_steps_section": self._git_steps_section(branch),
            },
        )

    def _log_patch(self, artifact: CodeIncrement, label: str = "patch") -> None:
        log.info(
            f"Developer: {label} ready — "
            f"+{len(artifact.patch.added)} added, "
            f"~{len(artifact.patch.modified)} modified, "
            f"-{len(artifact.patch.deleted)} deleted"
        )
        if artifact.pr_url:
            log.info(f"Developer: PR at {artifact.pr_url} (branch '{artifact.branch}')")

    async def _run_local(self, prompt: str) -> CodeIncrement:
        options: ChatOptions[CodeIncrement] = {"response_format": CodeIncrement}
        try:
            response = await asyncio.wait_for(self.agent.run(prompt, options=options), timeout=150.0)
        except asyncio.TimeoutError:
            log.error("Developer: LLM timed out.")
            raise
        artifact = self._parse(response.value, CodeIncrement)
        if artifact is None:
            raise ValueError("Developer: LLM returned no valid CodeIncrement.")
        artifact.pr_url = None
        artifact.branch = None
        return artifact

    async def _run_integrated(self, prompt: str, branch: str) -> CodeIncrement:
        """Multi-turn call with GitHub MCP tools. AgentSession preserves tool
        call state across turns; the context manager closes the MCP connection."""
        async with self.agent:
            response = await self.agent.run(prompt, session=AgentSession())

        text = last_assistant_json(response, required_keys=("patch",))
        if not text:
            raise ValueError(
                "Developer: LLM produced no JSON CodeIncrement in any assistant message — "
                "the turn likely ended before the model emitted structured output."
            )
        try:
            artifact = CodeIncrement.model_validate_json(text)
        except ValidationError as e:
            raise ValueError(f"Developer: invalid CodeIncrement: {e}") from e

        artifact.branch = branch
        if not artifact.pr_url:
            raise ValueError("Developer: LLM did not return a pr_url.")
        return artifact

    async def _run_agent(self, prompt: str, branch: str | None) -> CodeIncrement:
        # Two transient failure modes covered here:
        #   (a) the LLM occasionally drops out of structured-output mode or
        #       truncates JSON on long prompts, surfacing as ValueError;
        #   (b) the upstream model server briefly disconnects (500 errors),
        #       surfacing as ChatClientException or generic Exception from the
        #       framework. Either resolves on retry; only persistent failure
        #       escalates to the Human Gate. A short delay between attempts
        #       gives the upstream a chance to recover from (b).
        last_exc: Exception | None = None
        for attempt in range(1, 4):  # up to 3 LLM attempts
            try:
                if self._repo_name:
                    if branch is None:
                        raise ValueError("Developer: integrated mode requires a branch.")
                    return await self._run_integrated(prompt, branch)
                return await self._run_local(prompt)
            except Exception as e:
                last_exc = e
                log.warning(
                    f"Developer: attempt {attempt}/3 failed ({type(e).__name__}: {e!s:.200}); "
                    f"{'retrying after delay' if attempt < 3 else 'escalating to HITL'}."
                )
                if attempt < 3:
                    await asyncio.sleep(2 * attempt)  # 2s, 4s back-off
        assert last_exc is not None
        raise last_exc

    async def _execute_and_emit(
        self,
        prompt: str,
        branch: str | None,
        state: WorkflowState,
        ctx: WorkflowContext[Any, Any],
        log_label: str = "patch",
    ) -> None:
        try:
            artifact = await self._run_agent(prompt, branch)
        except Exception as e:
            await self._emit_failure_hitl(ctx, state, e)
            return
        if not self._repo_name and state.artifact is not None:
            artifact.patch = merge_patches(state.artifact.patch, artifact.patch)
            log.info(
                f"Developer: cumulative patch — "
                f"+{len(artifact.patch.added)} added, "
                f"~{len(artifact.patch.modified)} modified, "
                f"-{len(artifact.patch.deleted)} deleted"
            )
        else:
            self._log_patch(artifact, label=log_label)
        state.artifact = artifact
        state.pr_url = artifact.pr_url
        state.human_guidance = None
        set_workflow_state(ctx, state)
        await ctx.send_message(artifact)

    async def _emit_failure_hitl(self, ctx: WorkflowContext[Any, Any], state: WorkflowState, exc: Exception) -> None:
        story_title = state.current_story.title if state.current_story else "(unknown)"
        await super()._emit_failure_hitl(
            ctx,
            agent_name="Developer",
            return_to="Developer",
            story_title=story_title,
            exc=exc,
            extra_options=[HitlOption(label=HitlLabel.GUIDANCE, description="Provide guidance and retry")],
            guidance_prompt="Enter guidance for the developer",
        )

    @handler
    async def develop_story(
        self,
        story: UserStory,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        log.info(f"Developer: implementing story: {story.title!r}")
        state = get_workflow_state(ctx)
        state.current_story = story
        set_workflow_state(ctx, state)
        branch = self._resolve_story_branch(story)
        await self._execute_and_emit(
            prompt=self._build_new_story_prompt(story, state, branch or ""),
            branch=branch,
            state=state,
            ctx=ctx,
        )

    @handler
    async def revise_from_reviewer(
        self,
        feedback: ReviewerFeedback,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        state.revision_count += 1
        log.info(f"Developer: revision {state.revision_count}: {feedback.feedback[:120]}...")
        set_workflow_state(ctx, state)

        if not state.current_story:
            raise ValueError("Developer: revise_from_reviewer called with no current story in state.")
        # Revisions stay on the same branch as the artifact under review — for a
        # bug-fix attempt, that's the bugfix branch, not the original story branch.
        branch = (
            state.artifact.branch if state.artifact and state.artifact.branch else None
        ) or self._resolve_story_branch(state.current_story)
        await self._execute_and_emit(
            prompt=await self._build_revise_prompt(feedback, state, branch or ""),
            branch=branch,
            state=state,
            ctx=ctx,
            log_label="revision patch",
        )

    @handler
    async def fix_qa_bug(
        self,
        feedback: QAFeedback,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        state.bug_fix_count += 1
        state.revision_count = 0
        log.info(f"Developer: QA bug fix attempt {state.bug_fix_count}: {feedback.feedback[:120]}...")
        set_workflow_state(ctx, state)

        if not state.current_story:
            raise ValueError("Developer: fix_qa_bug called with no current story in state.")

        if state.bug_fix_count >= state.max_bug_fixes:
            log.warning(f"Developer: max bug fixes ({state.max_bug_fixes}) reached for '{state.current_story.title}'.")
            await ctx.send_message(
                HitlRequest(
                    return_to="Developer",
                    agent="Developer",
                    reason=f"Max bug fixes ({state.max_bug_fixes}) reached — QA keeps failing after merge.",
                    blocks=[
                        kv_block(
                            {
                                "Story": state.current_story.title,
                                "Bug fix attempts": str(state.bug_fix_count),
                            }
                        ),
                        HitlTextBlock(title="Last QA feedback", body=feedback.feedback),
                    ],
                    options=[
                        HitlOption(label=HitlLabel.RETRY, description="Give the developer one more attempt"),
                        HitlOption(label=HitlLabel.GUIDANCE, description="Provide guidance and retry"),
                        HitlOption(label=HitlLabel.SKIP, description="Skip this story and move to the next"),
                        HitlOption(label=HitlLabel.ABORT, description="Stop the workflow entirely"),
                    ],
                    guidance_prompt="Enter guidance for the developer",
                )
            )
            return

        branch = self._resolve_bugfix_branch(state.current_story, state.bug_fix_count)
        prompt = self._build_bugfix_prompt(feedback, state, branch or "")
        state.artifact = None
        set_workflow_state(ctx, state)
        await self._execute_and_emit(
            prompt=prompt,
            branch=branch,
            state=state,
            ctx=ctx,
            log_label="bugfix patch",
        )

    @handler
    async def handle_hitl_decision(
        self,
        decision: HitlDecision,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus],
    ) -> None:
        state = get_workflow_state(ctx)
        if not state.current_story:
            log.error("Developer: received HITL decision but no current story in state.")
            return

        if await self._handle_terminal_hitl(
            decision, ctx, story_title=state.current_story.title, gate_name="Developer"
        ):
            return

        state.revision_count = 0
        state.bug_fix_count = 0
        state.artifact = None
        if decision.label == HitlLabel.GUIDANCE and decision.guidance:
            state.human_guidance = decision.guidance
            log.info(f"Developer: retrying with human guidance: {decision.guidance!r}")
        else:
            log.info("Developer: retrying on human request.")
        set_workflow_state(ctx, state)

        branch = self._resolve_story_branch(state.current_story)
        await self._execute_and_emit(
            prompt=self._build_new_story_prompt(state.current_story, state, branch or ""),
            branch=branch,
            state=state,
            ctx=ctx,
            log_label="retry patch",
        )
