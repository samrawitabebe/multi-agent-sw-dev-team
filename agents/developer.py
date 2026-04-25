import asyncio

from agent_framework import ChatOptions, WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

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
    ReviewResult,
    UserStory,
    WorkflowState,
)
from utils.formatters import build_patch_context, format_acceptance_criteria, format_codebase
from utils.logging import log
from utils.prompts import get_prompt
from utils.state import get_workflow_state, set_workflow_state

_RECOVERY_HINT = (
    "IMPORTANT: Your previous response did not produce a valid JSON CodeIncrement. "
    "Do NOT call any tools in this recovery step. Output ONLY the JSON "
    "CodeIncrement now. Set `branch` to null and `pr_number` to null — their "
    "real values cannot be verified from this step."
)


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
        return get_prompt("developer-agent-instructions", variables={"git_instructions": git_instructions})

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
        return (
            f"Existing Codebase (for reference only — do NOT copy unchanged files):\n"
            f"{format_codebase(repo.read_main_tree())}"
        )

    def _log_patch(self, artifact: CodeIncrement, label: str = "patch") -> None:
        log.info(
            f"Developer: {label} ready — "
            f"+{len(artifact.patch.added)} added, "
            f"~{len(artifact.patch.modified)} modified, "
            f"-{len(artifact.patch.deleted)} deleted"
        )
        if artifact.pr_number:
            log.info(f"Developer: PR #{artifact.pr_number} opened on branch '{artifact.branch}'")

    def _build_user_prompt(self, message: UserStory | ReviewResult, state: WorkflowState) -> str:
        if isinstance(message, UserStory):
            story = state.current_story or message
            return get_prompt(
                "developer-implement-story",
                variables={
                    "title": story.title,
                    "description": story.description,
                    "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                    "guidance_section": self._guidance_section(state),
                    "codebase_section": self._codebase_section(),
                },
            )
        if isinstance(message, ReviewResult):
            story = state.current_story
            artifact = state.artifact
            if not artifact:
                raise ValueError("Developer: revision requested but no artifact in state.")
            return get_prompt(
                "developer-revise-story",
                variables={
                    "title": story.title,
                    "description": story.description,
                    "acceptance_criteria": format_acceptance_criteria(story.acceptance_criteria),
                    "feedback": message.feedback,
                    "guidance_section": self._guidance_section(state),
                    "previous_code": build_patch_context(artifact),
                },
            )
        raise ValueError(f"Developer: unsupported message type: {type(message)}")

    async def _run_with_recovery(self, prompt: str, options: ChatOptions[None]) -> CodeIncrement:
        response = await self.agent.run(prompt, options=options)
        artifact = self._parse(response.value, CodeIncrement)
        if artifact is not None:
            return artifact

        log.warning("Developer: primary output empty — attempting recovery.")
        recovery = await self.agent.run(f"{prompt}\n\n{_RECOVERY_HINT}", options=options)
        artifact = self._parse(recovery.value, CodeIncrement)

        if artifact is None:
            raise ValueError("Developer: LLM returned no valid CodeIncrement after recovery.")

        if self._repo_name and not artifact.pr_number:
            raise ValueError(
                "Developer: integrated mode produced no PR number after recovery — "
                "tool calls did not complete. Check GitHub MCP connectivity."
            )
        return artifact

    async def _run_agent(self, prompt: str) -> CodeIncrement:
        options: ChatOptions[None] = {
            "response_format": {"type": "json_schema", "schema": CodeIncrement.model_json_schema()}
        }
        try:
            if self._repo_name:
                async with self.agent:
                    return await self._run_with_recovery(prompt, options)

            response = await asyncio.wait_for(self.agent.run(prompt, options=options), timeout=150.0)
        except asyncio.TimeoutError:
            log.error("Developer: LLM timed out.")
            raise

        artifact = self._parse(response.value, CodeIncrement)
        if artifact is None:
            raise ValueError("Developer: LLM returned no valid CodeIncrement.")
        return artifact

    @handler
    async def develop(
        self,
        message: UserStory | ReviewResult,
        ctx: WorkflowContext[CodeIncrement | DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)

        if isinstance(message, UserStory):
            log.info(f"Developer: implementing new story: {message.title!r}")

        elif isinstance(message, ReviewResult):
            state.revision_count += 1
            set_workflow_state(ctx, state)

            if state.revision_count >= state.max_revisions:
                log.warning(
                    f"Developer: max revisions ({state.max_revisions}) reached "
                    f"for '{state.current_story.title}' — requesting human input."
                )
                await ctx.send_message(
                    HitlRequest(
                        return_to="Developer",
                        agent="Developer",
                        reason=f"Max revisions ({state.max_revisions}) reached without passing Review/QA.",
                        context={
                            "Story": state.current_story.title,
                            "Last feedback": message.feedback,
                            "Revisions so far": str(state.revision_count),
                        },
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

            log.info(f"Developer: revising code (revision {state.revision_count}): {message.feedback[:120]}...")

        artifact = await self._run_agent(self._build_user_prompt(message, state))

        self._log_patch(artifact)

        state = get_workflow_state(ctx)
        state.artifact = artifact
        state.pr_number = artifact.pr_number
        state.human_guidance = None
        set_workflow_state(ctx, state)
        await ctx.send_message(artifact)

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

        story_title = state.current_story.title

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="Developer"):
            return

        state.revision_count = 0
        if decision.label == HitlLabel.GUIDANCE and decision.guidance:
            state.human_guidance = decision.guidance
            log.info(f"Developer: retrying with human guidance: {decision.guidance!r}")
        else:
            log.info("Developer: retrying on human request.")

        set_workflow_state(ctx, state)

        artifact = await self._run_agent(self._build_user_prompt(state.current_story, state))

        self._log_patch(artifact, label="retry patch")

        state = get_workflow_state(ctx)
        state.artifact = artifact
        state.pr_number = artifact.pr_number
        state.human_guidance = None
        set_workflow_state(ctx, state)
        await ctx.send_message(artifact)
