from pathlib import Path

from agent_framework import Executor, WorkflowContext, handler

from hitl.labels import HitlLabel
from models import (
    Backlog,
    DeploymentRecord,
    DeploymentStatus,
    HitlDecision,
    HitlOption,
    HitlRequest,
    QAFeedback,
    UserStory,
    kv_block,
)
from sandbox.profiles import detect_profile, plan_from_profile
from utils.deployment_report import render_report
from utils.logging import log
from utils.state import get_workflow_state, set_workflow_state
from utils.text import slug


class BacklogManager(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "BacklogManager")

    @handler
    async def process_next(
        self,
        incoming: Backlog | DeploymentStatus | QAFeedback,
        ctx: WorkflowContext[UserStory | DeploymentStatus | QAFeedback | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)

        if isinstance(incoming, Backlog):
            log.info(f"Backlog received: {len(incoming.stories)} stories.")
            state.pending_stories = list(incoming.stories)
            state.total_stories = len(incoming.stories)

        if isinstance(incoming, QAFeedback):
            if state.current_story:
                state.deployment_log.append(
                    DeploymentRecord(
                        story_title=state.current_story.title,
                        story_description=state.current_story.description,
                        acceptance_criteria=list(state.current_story.acceptance_criteria),
                        status="SUCCESS",
                        details=incoming.feedback,
                    )
                )
                log.info(f"Completed story {self._story_progress(state)}: {state.current_story.title}")
            self._reset_per_story(state)

        if isinstance(incoming, DeploymentStatus):
            if state.current_story:
                state.deployment_log.append(
                    DeploymentRecord(
                        story_title=state.current_story.title,
                        story_description=state.current_story.description,
                        acceptance_criteria=list(state.current_story.acceptance_criteria),
                        status=incoming.status,
                        details=incoming.details,
                    )
                )
                progress = self._story_progress(state)
                if incoming.status == "SKIPPED":
                    log.warning(f"Skipped story {progress}: {state.current_story.title} — {incoming.details}")
                elif incoming.status == "FAILED":
                    log.error(f"Failed story {progress}: {state.current_story.title} — {incoming.details}")
                elif incoming.status == "ABORTED":
                    set_workflow_state(ctx, state)
                    await ctx.send_message(incoming)
                    return
                self._reset_per_story(state)
            else:
                set_workflow_state(ctx, state)
                if incoming.status == "SUCCESS":
                    await ctx.send_message(
                        DeploymentStatus(
                            environment=incoming.environment,
                            status="COMPLETE",
                            details=incoming.details,
                        )
                    )
                else:
                    await ctx.send_message(
                        DeploymentStatus(
                            environment=incoming.environment,
                            status="ABORTED",
                            details=f"Final deploy {incoming.status}: {incoming.details}",
                        )
                    )
                return

        if not state.pending_stories:
            log.info("No more stories in backlog — requesting final delivery approval.")
            set_workflow_state(ctx, state)
            await ctx.send_message(
                HitlRequest(
                    return_to="BacklogManager",
                    agent="BacklogManager",
                    reason="All stories processed. Approve final delivery?",
                    blocks=[
                        kv_block(
                            {
                                "Successful": str(sum(1 for r in state.deployment_log if r.status == "SUCCESS")),
                                "Skipped": str(sum(1 for r in state.deployment_log if r.status == "SKIPPED")),
                                "Failed": str(sum(1 for r in state.deployment_log if r.status == "FAILED")),
                            },
                            title="Story outcomes",
                        ),
                    ],
                    options=[
                        HitlOption(label=HitlLabel.PROCEED, description="Build and ship the final image"),
                        HitlOption(label=HitlLabel.ABORT, description="Abort without finalizing delivery"),
                    ],
                )
            )
            return

        current_story = state.pending_stories.pop(0)
        state.current_story = current_story
        set_workflow_state(ctx, state)
        total = state.total_stories or len(state.deployment_log) + len(state.pending_stories) + 1
        story_number = len(state.deployment_log) + 1
        log.info(f"Starting story {story_number}/{total}: {current_story.title}")
        await ctx.send_message(current_story)

    @handler
    async def finalize_delivery(
        self,
        decision: HitlDecision,
        ctx: WorkflowContext[DeploymentStatus | QAFeedback],
    ) -> None:
        if decision.label == HitlLabel.ABORT:
            log.warning("BacklogManager: final delivery aborted by human.")
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="ABORTED",
                    details="Final delivery aborted by human.",
                )
            )
            return
        log.info("BacklogManager: final delivery approved — triggering DevOps deploy.")
        await ctx.send_message(QAFeedback(is_approved=True, feedback="Final delivery approved by human."))

    @staticmethod
    def _story_progress(state) -> str:
        total = state.total_stories or len(state.deployment_log) + len(state.pending_stories)
        return f"{len(state.deployment_log)}/{total}"

    @staticmethod
    def _reset_per_story(state) -> None:
        state.revision_count = 0
        state.bug_fix_count = 0
        state.artifact = None
        state.current_story = None
        state.human_guidance = None
        state.pending_reviewer_feedback = None
        state.qa_feedback_history = []


class End(Executor):
    def __init__(
        self,
        project_name: str,
        repo,
        deploy_dir: Path | None = None,
        id: str | None = None,
    ):
        from config import DEPLOY_DIR

        super().__init__(id=id or "end")
        self._project_name = project_name
        self._repo = repo
        self._deploy_dir = deploy_dir or DEPLOY_DIR

    @handler
    async def finalize(self, data: DeploymentStatus | HitlDecision, ctx: WorkflowContext) -> None:
        state = get_workflow_state(ctx)
        if isinstance(data, DeploymentStatus) and data.status == "ABORTED":
            log.warning(f"Workflow ended: ABORTED — {data.details}")
        else:
            log.info("Project completed successfully!")
        self._write_report(state)

    def _write_report(self, state) -> None:
        if not state.deployment_log:
            return
        project_slug = slug(self._project_name)
        tar_path = self._deploy_dir / f"{project_slug}.tar"
        tag = f"app-{project_slug}:deploy"

        tree = self._repo.read_main_tree()
        if tree:
            profile = detect_profile(tree)
            plan = plan_from_profile(tree, profile)
            port = plan.port
            test_cmd = plan.test_cmd
        else:
            port = 8000
            test_cmd = ""

        report = render_report(
            project_name=self._project_name,
            log=state.deployment_log,
            image_tag=tag,
            tar_path=tar_path,
            port=port,
            test_cmd=test_cmd,
        )
        self._deploy_dir.mkdir(parents=True, exist_ok=True)
        out_path = self._deploy_dir / f"{project_slug}-REPORT.md"
        out_path.write_text(report, encoding="utf-8")
        log.info(f"End: deployment report written to {out_path}.")
