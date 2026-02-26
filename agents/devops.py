from agent_framework import Executor, handler, WorkflowContext
from utils import (
    get_current_artifact,
)
from config import repo
from models import ReviewResult, DeploymentStatus, CodeIncrement
from utils import log


class DevOps(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "DevOps")

    @handler
    async def deploy_locally(
        self, review: ReviewResult, ctx: WorkflowContext[DeploymentStatus]
    ) -> None:
        log.info("Merging verified code into the main branch (local disk)...")

        artifact_data = get_current_artifact(ctx)
        artifact = CodeIncrement(**artifact_data)

        repo.create_working_copy()
        working_tree = repo.read_working_tree()

        working_tree.update(artifact.patch.added)
        working_tree.update(artifact.patch.modified)

        for f in artifact.patch.deleted:
            working_tree.pop(f, None)

        repo.reset_working()
        repo.write_tree(working_tree, repo.working)

        repo.overwrite_main(repo.read_working_tree())

        status = DeploymentStatus(
            environment="local", status="success", details="Merged code to main branch."
        )
        await ctx.send_message(status)
