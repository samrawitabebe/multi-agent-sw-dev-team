import asyncio
import json
import re
import textwrap

from agent_framework import Agent, Executor, WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from config import GITHUB_OWNER, repo
from memory import ProjectMemory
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
from tools.mcp_tools import github_mcp_tool
from utils import (
    build_patch_context,
    format_codebase,
    get_prompt,
    get_workflow_state,
    log,
    set_workflow_state,
)


class Developer(Executor):
    def __init__(
        self,
        client: OpenAIChatCompletionClient,
        memory: ProjectMemory,
        repo_name: str | None = None,
        id: str | None = None,
    ):
        super().__init__(id=id or "Developer")
        self.client = client
        self.memory = memory
        self._repo_name = repo_name

        if repo_name:
            git_instructions = get_prompt(
                "developer-git-instructions",
                variables={"owner": GITHUB_OWNER, "repo_name": repo_name},
            )
        else:
            git_instructions = ""

        agent_kwargs = dict(
            name="DeveloperAgent",
            instructions=get_prompt("developer-agent-instructions", variables={"git_instructions": git_instructions}),
            client=self.client,
            context_providers=memory.context_providers_for("DeveloperAgent"),
        )
        if repo_name:
            agent_kwargs["tools"] = [github_mcp_tool("developer")]
        self.agent = Agent(**agent_kwargs)

    def _build_user_prompt(self, state: WorkflowState, message: UserStory | ReviewResult) -> str:
        story = state.current_story
        guidance_section = f"\nHuman Guidance:\n{state.human_guidance}\n" if state.human_guidance else ""
        codebase_section = (
            ""
            if self._repo_name
            else (
                f"Existing Codebase (for reference only — do NOT copy unchanged files):\n"
                f"{format_codebase(repo.read_main_tree())}"
            )
        )

        if isinstance(message, UserStory):
            return textwrap.dedent(f"""
                Task: Implement the following user story.

                Title: {story.title}
                Description: {story.description}
                Acceptance Criteria:
                {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}
                {guidance_section}
                {codebase_section}

                CRITICAL: You MUST produce a non-empty patch. If the endpoint or feature
                does not yet exist in the codebase above, add or modify the relevant files.
                An empty patch (0 added, 0 modified, 0 deleted) means you did nothing — that
                is NEVER acceptable for a new story implementation.
                """).strip()

        elif isinstance(message, ReviewResult):
            artifact = state.artifact
            if not artifact:
                raise ValueError("Developer: revision requested but no artifact in state.")
            return textwrap.dedent(f"""
                Task: Revise the implementation based on reviewer feedback.

                Story: {story.title}
                Description: {story.description}
                Acceptance Criteria:
                {chr(10).join(f"- {c}" for c in story.acceptance_criteria)}

                Feedback:
                {message.feedback}
                {guidance_section}
                Previous Code:
                {build_patch_context(artifact)}

                IMPORTANT: Your response must include ALL files needed (both existing and new/changed).
                Do not omit files that were already correct — include them in 'modified' if changed,
                or re-include them in 'added' if new.
                """).strip()

        raise ValueError(f"Developer: unsupported message type: {type(message)}")

    @staticmethod
    def _parse_artifact(text: str | None) -> CodeIncrement | None:
        if not text:
            return None
        cleaned = re.sub(r"<\|[^|]*\|>", "", text).strip()
        candidates = [cleaned]
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            candidates.append(match.group())
        for candidate in candidates:
            try:
                return CodeIncrement(**json.loads(candidate))
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
        return None

    async def _run_agent(self, prompt: str) -> CodeIncrement:
        try:
            if self._repo_name:
                async with self.agent:
                    response = await self.agent.run(prompt)
                    artifact = self._parse_artifact(response.text)
                    if artifact is None:
                        log.warning(
                            f"Developer: primary output not parseable — attempting recovery. "
                            f"Head: {(response.text or '')[:300]!r}"
                        )
                        recovery_prompt = (
                            f"{prompt}\n\n"
                            "IMPORTANT: Your previous response was not a valid JSON CodeIncrement. "
                            "Do NOT call any tools in this recovery step. Output ONLY the JSON "
                            "CodeIncrement now — no prose, no channel tokens. "
                            "Set `branch` to null and `pr_number` to null in this response — "
                            "their real values cannot be verified from this step. Never copy "
                            "branch names or PR numbers from the project memory or prior stories."
                        )
                        options = {
                            "response_format": {
                                "type": "json_schema",
                                "schema": CodeIncrement.model_json_schema(),
                            }
                        }
                        recovery = await self.agent.run(recovery_prompt, options=options)
                        raw = recovery.value
                        if isinstance(raw, CodeIncrement):
                            return raw
                        if isinstance(raw, dict):
                            return CodeIncrement(**raw)
                        artifact = self._parse_artifact(recovery.text)
                    if artifact is None:
                        raise ValueError("Developer: LLM returned no valid CodeIncrement.")
                    return artifact
            else:
                options = {"response_format": {"type": "json_schema", "schema": CodeIncrement.model_json_schema()}}
                response = await asyncio.wait_for(self.agent.run(prompt, options=options), timeout=150.0)
                raw = response.value
        except asyncio.TimeoutError:
            log.error("Developer: LLM timed out.")
            raise

        if not raw:
            raise ValueError("Developer: LLM returned no valid CodeIncrement.")

        return CodeIncrement(**raw) if isinstance(raw, dict) else raw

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
                            HitlOption(label="Retry", description="Give the developer one more attempt"),
                            HitlOption(label="Guidance", description="Provide guidance and retry"),
                            HitlOption(label="Skip", description="Skip this story and move to the next"),
                            HitlOption(label="Abort", description="Stop the workflow entirely"),
                        ],
                        guidance_prompt="Enter guidance for the developer",
                    )
                )
                return

            log.info(f"Developer: revising code (revision {state.revision_count}): {message.feedback[:120]}...")

        artifact = await self._run_agent(self._build_user_prompt(state, message))

        log.info(
            f"Developer: patch ready — "
            f"+{len(artifact.patch.added)} added, "
            f"~{len(artifact.patch.modified)} modified, "
            f"-{len(artifact.patch.deleted)} deleted"
        )
        if artifact.pr_number:
            log.info(f"Developer: PR #{artifact.pr_number} opened on branch '{artifact.branch}'")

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

        if decision.label == "Skip":
            log.info("Developer: story skipped by human.")
            set_workflow_state(ctx, state)
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="SKIPPED",
                    details=f"Story '{state.current_story.title}' skipped by human after {state.max_revisions} revisions.",
                )
            )
            return

        if decision.label == "Abort":
            set_workflow_state(ctx, state)
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="ABORTED",
                    details="Workflow aborted by human at developer gate.",
                )
            )
            return

        state.revision_count = 0
        if decision.label == "Guidance" and decision.guidance:
            state.human_guidance = decision.guidance
            log.info(f"Developer: retrying with human guidance: {decision.guidance!r}")
        else:
            log.info("Developer: retrying on human request.")

        set_workflow_state(ctx, state)

        artifact = await self._run_agent(self._build_user_prompt(state, state.current_story))

        log.info(
            f"Developer: retry patch ready — "
            f"+{len(artifact.patch.added)} added, "
            f"~{len(artifact.patch.modified)} modified, "
            f"-{len(artifact.patch.deleted)} deleted"
        )
        if artifact.pr_number:
            log.info(f"Developer: PR #{artifact.pr_number} opened on branch '{artifact.branch}'")

        state = get_workflow_state(ctx)
        state.artifact = artifact
        state.pr_number = artifact.pr_number
        state.human_guidance = None
        set_workflow_state(ctx, state)
        await ctx.send_message(artifact)
