from agent_framework import WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcExecutor
from config import GITHUB_OWNER, repo
from hitl.labels import HitlLabel, HitlMixin
from memory.project import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlOption, HitlRequest, ReviewResult
from utils.logging import log
from utils.prompts import get_prompt
from utils.state import get_workflow_state


class DevOps(SdlcExecutor, HitlMixin):
    def __init__(
        self,
        memory: ProjectMemory,
        client: OpenAIChatCompletionClient | None = None,
        repo_name: str | None = None,
        id: str | None = None,
    ):
        self._repo_name = repo_name
        super().__init__(client=client, memory=memory, load_standards=True, id=id)

    def _agent_name(self) -> str:
        return "DevOpsAgent"

    def _instructions(self) -> str:
        return get_prompt(
            "devops-agent-instructions",
            variables={
                "project_constitution": self._standards
                or "(no project constitution provided — proceed with best judgement)"
            },
        )

    def _tools(self) -> list | None:
        if not self._repo_name:
            return None
        from tools.mcp_tools import github_mcp_tool

        return [github_mcp_tool("devops")]

    @handler
    async def configure(self, goal: str, ctx: WorkflowContext[str | DeploymentStatus]) -> None:
        if not self._repo_name or self._agent is None:
            log.info("DevOps: local mode — skipping configuration, forwarding goal to ProductOwner.")
            await ctx.send_message(goal)
            return

        log.info(f"DevOps: configuring repo '{GITHUB_OWNER}/{self._repo_name}'.")
        prompt = get_prompt(
            "devops-configure-task",
            variables={
                "owner": GITHUB_OWNER,
                "repo": self._repo_name,
                "goal": goal,
                "project_constitution": self._standards or "(none provided)",
            },
        )
        try:
            async with self._agent:
                await self._agent.run(prompt)
            log.info("DevOps: configuration complete.")
        except Exception as e:
            log.error(f"DevOps: configuration failed ({e}) — forwarding goal to ProductOwner.")
        await ctx.send_message(goal)

    @handler
    async def deploy(
        self,
        review: ReviewResult,
        ctx: WorkflowContext[DeploymentStatus | ReviewResult | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        artifact = state.artifact

        if not artifact:
            log.error("DevOps: no artifact found in state. Aborting.")
            await ctx.send_message(
                DeploymentStatus(environment="local", status="FAILED", details="No artifact to deploy.")
            )
            return

        story_title = state.current_story.title if state.current_story else "Unknown"
        revision_note = f"{state.revision_count} revision(s) needed" if state.revision_count > 0 else "first attempt"
        smoke_summary = "(no execution result)"
        if state.execution_result:
            lines = state.execution_result.smoke_output.splitlines()
            smoke_summary = "; ".join(line for line in lines if line.startswith("SMOKE")) or "(smoke tests skipped)"

        await ctx.send_message(
            HitlRequest(
                return_to="DevOps",
                agent="DevOps",
                reason="Ready to merge story to main branch.",
                context={
                    "Story": story_title,
                    "Effort": revision_note,
                    "Smoke results": smoke_summary,
                    "Files changed": f"+{len(artifact.patch.added)} added, ~{len(artifact.patch.modified)} modified, -{len(artifact.patch.deleted)} deleted",
                },
                options=[
                    HitlOption(label=HitlLabel.DEPLOY, description="Merge this story to main branch"),
                    HitlOption(label=HitlLabel.REJECT, description="Send back to Developer for more work"),
                    HitlOption(label=HitlLabel.SKIP, description="Skip this story without deploying"),
                    HitlOption(label=HitlLabel.ABORT, description="Stop the workflow entirely"),
                ],
            )
        )

    @handler
    async def handle_hitl_decision(
        self,
        decision: HitlDecision,
        ctx: WorkflowContext[DeploymentStatus | ReviewResult],
    ) -> None:
        state = get_workflow_state(ctx)
        artifact = state.artifact
        story_title = state.current_story.title if state.current_story else "Unknown"

        if await self._handle_terminal_hitl(decision, ctx, story_title=story_title, gate_name="DevOps"):
            return

        if decision.label == HitlLabel.REJECT:
            log.info("DevOps: human rejected deployment — sending back to Developer.")
            await ctx.send_message(
                ReviewResult(
                    is_approved=False,
                    feedback="Human reviewer rejected this story at the deployment gate. Please revise.",
                )
            )
            return

        log.info("Merging verified code into the main branch (local disk)...")
        commit_slug = repo.commit(artifact.patch, story_title)
        log.info(f"DevOps: committed as '{commit_slug}'.")

        await self._memory.store(state)

        await ctx.send_message(
            DeploymentStatus(environment="local", status="SUCCESS", details="Merged code to main branch.")
        )
