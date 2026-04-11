from agent_framework import Executor, handler, WorkflowContext
from config import repo
from models import ReviewResult, DeploymentStatus
from utils import log, get_workflow_state


class DevOps(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "DevOps")

    @handler
    async def deploy_locally(
        self, review: ReviewResult, ctx: WorkflowContext[DeploymentStatus]
    ) -> None:
        log.info("Merging verified code into the main branch (local disk)...")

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

        repo.create_working_copy()
        working_tree = repo.read_working_tree()

        working_tree.update(artifact.patch.added)
        working_tree.update(artifact.patch.modified)

        for f in artifact.patch.deleted:
            working_tree.pop(f, None)

        repo.reset_working()
        repo.write_tree(working_tree, repo.working)
        repo.overwrite_main(repo.read_working_tree())

        await ctx.send_message(
            DeploymentStatus(
                environment="local",
                status="success",
                details="Merged code to main branch.",
            )
        )
