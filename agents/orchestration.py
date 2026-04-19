from agent_framework import Executor, WorkflowContext, handler

from models import Backlog, DeploymentStatus, HitlDecision, UserStory
from utils import get_workflow_state, log, set_workflow_state


class BacklogManager(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "BacklogManager")

    @handler
    async def process_next(
        self,
        incoming: Backlog | DeploymentStatus,
        ctx: WorkflowContext[UserStory | DeploymentStatus],
    ) -> None:
        state = get_workflow_state(ctx)

        # Initialize backlog if starting
        if isinstance(incoming, Backlog):
            log.info(f"Backlog received: {len(incoming.stories)} stories.")
            state.pending_stories = incoming.stories

        # Reset per-story state on every DeploymentStatus (success or skipped)
        if isinstance(incoming, DeploymentStatus):
            if incoming.status == "SKIPPED":
                log.warning(f"Story skipped: {incoming.details}")
            elif incoming.status == "FAILED":
                log.error(f"Deployment failed: {incoming.details}")
            elif incoming.status == "ABORTED":
                await ctx.send_message(incoming)
                return
            state.revision_count = 0
            state.artifact = None
            state.current_story = None
            state.human_guidance = None

        if not state.pending_stories:
            log.info("No more stories in backlog.")
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="COMPLETE",
                    details="The project has been successfully finalized.",
                )
            )
            return

        # Pop next story
        current_story = state.pending_stories.pop(0)
        state.current_story = current_story

        set_workflow_state(ctx, state)

        log.info(f"Starting work on: {current_story.title}")

        await ctx.send_message(current_story)


class End(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "end")

    @handler
    async def finalize(self, data: DeploymentStatus | HitlDecision, ctx: WorkflowContext) -> None:
        if isinstance(data, DeploymentStatus) and data.status == "ABORTED":
            log.warning(f"Workflow ended: ABORTED — {data.details}")
            return
        log.info("Project completed successfully!")
