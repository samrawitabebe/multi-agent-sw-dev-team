from agent_framework import Agent, Executor, WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from config import GITHUB_OWNER, STANDARDS_PATH, repo
from memory import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlOption, HitlRequest, ReviewResult
from tools.mcp_tools import github_mcp_tool
from utils import get_prompt, get_workflow_state, log


def _summary(response) -> str:
    parts: list[str] = []
    for message in response.messages or []:
        for content in getattr(message, "contents", []) or []:
            if getattr(content, "type", None) == "text":
                text = getattr(content, "text", None)
                if text:
                    parts.append(text)
    return " ".join(parts).strip() or "(no summary)"


class DevOps(Executor):
    def __init__(
        self,
        memory: ProjectMemory,
        client: OpenAIChatCompletionClient | None = None,
        repo_name: str | None = None,
        id: str | None = None,
    ):
        super().__init__(id=id or "DevOps")
        self._memory = memory
        self._repo_name = repo_name
        self._client = client
        self._standards = self._load_standards()
        self._agent: Agent | None = None
        if client is not None and repo_name:
            self._agent = Agent(
                name="DevOpsAgent",
                instructions=get_prompt(
                    "devops-agent-instructions",
                    variables={
                        "project_constitution": self._standards
                        or "(no project constitution provided — proceed with best judgement)"
                    },
                ),
                client=client,
                tools=[github_mcp_tool("devops")],
                context_providers=memory.context_providers_for("DevOpsAgent"),
            )

    @staticmethod
    def _load_standards() -> str:
        if STANDARDS_PATH.exists():
            return STANDARDS_PATH.read_text(encoding="utf-8").strip()
        log.warning("DevOps: standards.md not found — proceeding without project constitution.")
        return ""

    @handler
    async def configure(
        self,
        goal: str,
        ctx: WorkflowContext[str | DeploymentStatus],
    ) -> None:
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
                response = await self._agent.run(prompt)
            log.info(f"DevOps: configuration report — {_summary(response)}")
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
                DeploymentStatus(
                    environment="local",
                    status="FAILED",
                    details="No artifact to deploy.",
                )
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
                    HitlOption(label="Deploy", description="Merge this story to main branch"),
                    HitlOption(label="Reject", description="Send back to Developer for more work"),
                    HitlOption(label="Skip", description="Skip this story without deploying"),
                    HitlOption(label="Abort", description="Stop the workflow entirely"),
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

        if decision.label == "Reject":
            log.info("DevOps: human rejected deployment — sending back to Developer.")
            await ctx.send_message(
                ReviewResult(
                    is_approved=False,
                    feedback="Human reviewer rejected this story at the deployment gate. Please revise.",
                )
            )
            return

        if decision.label == "Skip":
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="SKIPPED",
                    details=f"Story '{story_title}' skipped by human at deployment gate.",
                )
            )
            return

        if decision.label == "Abort":
            await ctx.send_message(
                DeploymentStatus(
                    environment="local", status="ABORTED", details="Workflow aborted by human at deployment gate."
                )
            )
            return

        log.info("Merging verified code into the main branch (local disk)...")
        repo.create_working_copy()
        working_tree = repo.read_working_tree()
        working_tree.update(artifact.patch.added)
        working_tree.update(artifact.patch.modified)
        for f in artifact.patch.deleted:
            working_tree.pop(f, None)
        repo.reset_working()
        repo.write_tree(working_tree, repo.working)
        repo.overwrite_main(repo.read_working_tree())

        await self._memory.store(state)

        await ctx.send_message(
            DeploymentStatus(environment="local", status="SUCCESS", details="Merged code to main branch.")
        )
