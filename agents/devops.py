from agent_framework import Executor, handler, WorkflowContext
from config import repo
from models import ReviewResult, DeploymentStatus
from utils import log, get_workflow_state, set_workflow_state
from hitl import request_human_input
from memory import ProjectMemory


class DevOps(Executor):
    def __init__(self, memory: ProjectMemory, id: str | None = None):
        super().__init__(id=id or "DevOps")
        self._memory = memory
        self._deployment_memory_tool = memory.devops_tools()

    @handler
    async def deploy_locally(
        self,
        review: ReviewResult,
        ctx: WorkflowContext[DeploymentStatus | ReviewResult],
    ) -> None:
        state = get_workflow_state(ctx)
        artifact = state.artifact

        if not artifact or not artifact.patch:
            log.error("DevOps: no artifact found in state. Aborting.")
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="FAILED",
                    details="No artifact to deploy.",
                )
            )
            return

        # --- HITL gate — always pause before deployment ---
        story_title = state.current_story.title if state.current_story else "Unknown"
        revision_note = (
            f"{state.revision_count} revision(s) needed"
            if state.revision_count > 0
            else "first attempt"
        )
        smoke_summary = "(no execution result)"
        if state.execution_result:
            lines = state.execution_result.smoke_output.splitlines()
            smoke_summary = (
                "; ".join(line for line in lines if line.startswith("SMOKE"))
                or "(smoke tests skipped)"
            )

        decision = await request_human_input(
            agent="DevOps",
            reason="Ready to merge story to main branch.",
            context={
                "Story": story_title,
                "Effort": revision_note,
                "Smoke results": smoke_summary,
                "Files changed": (
                    f"+{len(artifact.patch.added)} added, "
                    f"~{len(artifact.patch.modified)} modified, "
                    f"-{len(artifact.patch.deleted)} deleted"
                ),
            },
            options=[
                ("Deploy", "Merge this story to main branch"),
                ("Reject", "Send back to Developer for more work"),
                ("Skip", "Skip this story without deploying"),
                ("Abort", "Stop the workflow entirely"),
            ],
        )
        state.hitl_decisions.append(decision)
        set_workflow_state(ctx, state)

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
                    environment="local",
                    status="ABORTED",
                    details="Workflow aborted by human at deployment gate.",
                )
            )
            return

        # Deploy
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

        self._memory.store(state)

        await ctx.send_message(
            DeploymentStatus(
                environment="local",
                status="success",
                details="Merged code to main branch.",
            )
        )
