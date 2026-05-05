import tempfile
from pathlib import Path

from agent_framework import WorkflowContext, handler
from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcExecutor
from config import DEPLOY_DIR, GITHUB_OWNER, GITHUB_TOKEN, repo
from hitl.labels import HitlLabel, HitlMixin
from memory.project import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlRequest, QAFeedback, WorkflowState
from prompts import get_prompt
from repos.github import GithubRepository, clone_repo
from sandbox.executor import _docker_available, _run, _write_tree
from sandbox.models import ExecutionPlan
from sandbox.profiles import detect_profile, plan_from_profile
from utils.deployment_report import render_report
from utils.logging import log
from utils.state import get_workflow_state
from utils.text import slug

DEPLOY_OUTPUT_DIR = DEPLOY_DIR
DEPLOY_WORKFLOW_FILE = "deploy.yml"
DEPLOY_ARTIFACT_NAME = "docker-image"
DOCKER_BUILD_TIMEOUT = 240
DOCKER_SAVE_TIMEOUT = 60


class DevOps(SdlcExecutor, HitlMixin):
    def __init__(
        self,
        memory: ProjectMemory,
        client: OpenAIChatCompletionClient | None = None,
        repo_name: str | None = None,
        id: str | None = None,
    ):
        self._repo_name = repo_name
        self._github = GithubRepository(GITHUB_OWNER, repo_name, role="devops") if repo_name else None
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
        review: QAFeedback,
        ctx: WorkflowContext[DeploymentStatus | HitlRequest],
    ) -> None:
        state = get_workflow_state(ctx)
        try:
            await self._run_deploy(state, ctx)
        except Exception as e:
            await self._emit_failure_hitl(
                ctx,
                agent_name="DevOps",
                return_to="DevOps",
                story_title="(final delivery)",
                exc=e,
            )

    async def _run_deploy(
        self,
        state: WorkflowState,
        ctx: WorkflowContext[DeploymentStatus | HitlRequest],
    ) -> None:
        if self._repo_name:
            status = await self._deploy_integrated()
        else:
            status = await self._deploy_local_image(state)

        if status.status == "SUCCESS" and self._client is not None:
            tree = await self._read_final_tree()
            try:
                await self._memory.save_project_notes(self._client, state, tree)
            except Exception as e:
                # Memory persistence is optional — log and continue.
                log.warning(f"DevOps: project-notes persistence failed ({e}).")

        await ctx.send_message(status)

    @handler
    async def handle_hitl_decision(
        self,
        decision: HitlDecision,
        ctx: WorkflowContext[DeploymentStatus | HitlRequest],
    ) -> None:
        if await self._handle_terminal_hitl(decision, ctx, story_title="(final delivery)", gate_name="DevOps"):
            return
        if decision.label == HitlLabel.RETRY:
            log.info("DevOps: retrying deploy on operator request.")
            state = get_workflow_state(ctx)
            try:
                await self._run_deploy(state, ctx)
            except Exception as e:
                await self._emit_failure_hitl(
                    ctx,
                    agent_name="DevOps",
                    return_to="DevOps",
                    story_title="(final delivery)",
                    exc=e,
                )
            return
        await ctx.send_message(
            DeploymentStatus(environment="local", status="ABORTED", details="DevOps HITL fall-through.")
        )

    async def _read_final_tree(self) -> dict[str, str]:
        if self._repo_name and GITHUB_TOKEN:
            try:
                return await clone_repo(GITHUB_OWNER, self._repo_name, GITHUB_TOKEN)
            except Exception as e:
                log.warning(f"DevOps: could not clone repo for project notes ({e}).")
                return {}
        return repo.read_main_tree() or {}

    async def _deploy_local_image(self, state: WorkflowState) -> DeploymentStatus:
        tree = repo.read_main_tree()
        if not tree:
            return DeploymentStatus(
                environment="local", status="FAILED", details="repo/main is empty — nothing to package."
            )

        if not await _docker_available():
            return DeploymentStatus(environment="local", status="FAILED", details="Docker daemon is not available.")

        profile = detect_profile(tree)
        plan = plan_from_profile(tree, profile)
        if not plan.has_server and not plan.start_cmd:
            return DeploymentStatus(
                environment="local",
                status="FAILED",
                details="No runnable entry point detected in main — cannot build a deployable image.",
            )

        DEPLOY_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        tag = f"app-{slug(self._memory.project_name)}:deploy"
        tar_path = DEPLOY_OUTPUT_DIR / f"{slug(self._memory.project_name)}.tar"

        report = self._render_image_report(state, tag, tar_path, plan)

        with tempfile.TemporaryDirectory() as tmpdir:
            workdir = Path(tmpdir) / "build"
            workdir.mkdir()
            _write_tree(tree, workdir)
            (workdir / "Dockerfile").write_text(self._render_dockerfile(plan), encoding="utf-8")
            (workdir / "DEPLOYMENT_REPORT.md").write_text(report, encoding="utf-8")

            log.info(f"DevOps: building local image '{tag}'...")
            code, output = await _run("docker", "build", "-t", tag, ".", cwd=workdir, timeout=DOCKER_BUILD_TIMEOUT)
            if code != 0:
                return DeploymentStatus(
                    environment="local",
                    status="FAILED",
                    details=f"docker build failed (exit {code}):\n{output[-1500:]}",
                )

            log.info(f"DevOps: saving image to {tar_path}...")
            code, output = await _run("docker", "save", "-o", str(tar_path), tag, timeout=DOCKER_SAVE_TIMEOUT)
            if code != 0:
                return DeploymentStatus(
                    environment="local",
                    status="FAILED",
                    details=f"docker save failed (exit {code}):\n{output[-1500:]}",
                )

        details = (
            f"Image saved to {tar_path}.\n"
            f"  1. Load:  docker load -i {tar_path}\n"
            f"  2. Run:   docker run --rm -p {plan.port}:{plan.port} {tag}\n"
            f"  3. Hit:   curl http://localhost:{plan.port}/"
        )
        log.info(f"DevOps: local image ready —\n{details}")
        return DeploymentStatus(environment="local", status="SUCCESS", details=details)

    def _render_image_report(self, state: WorkflowState, tag: str, tar_path: Path, plan: ExecutionPlan) -> str:
        return render_report(
            project_name=self._memory.project_name,
            log=state.deployment_log,
            image_tag=tag,
            tar_path=tar_path,
            port=plan.port,
            test_cmd=plan.test_cmd,
        )

    @staticmethod
    def _render_dockerfile(plan: ExecutionPlan) -> str:
        install = plan.install_cmd or "true"
        cmd = plan.start_cmd or "python -c \"print('no start command configured')\""
        return f"FROM {plan.docker_image}\nWORKDIR /app\nCOPY . .\nRUN {install}\nEXPOSE {plan.port}\nCMD {cmd}\n"

    async def _deploy_integrated(self) -> DeploymentStatus:
        if not self._github:
            return DeploymentStatus(environment="github", status="FAILED", details="No repo configured.")

        tar_path = DEPLOY_OUTPUT_DIR / f"{slug(self._memory.project_name)}.tar"
        log.info(f"DevOps: triggering deploy.yml on {GITHUB_OWNER}/{self._repo_name}...")

        async with self._github as gh:
            try:
                await gh.trigger_workflow(DEPLOY_WORKFLOW_FILE)
            except Exception as e:
                msg = f"Failed to trigger deploy workflow: {e}"
                log.error(f"DevOps: {msg}")
                return DeploymentStatus(environment="github", status="FAILED", details=msg)

            run_id = await gh.wait_for_run_completion(DEPLOY_WORKFLOW_FILE)
            if run_id is None:
                return DeploymentStatus(
                    environment="github",
                    status="FAILED",
                    details="Deploy workflow did not finish successfully within the polling window.",
                )

            artifact_id = await gh.find_artifact(run_id, DEPLOY_ARTIFACT_NAME)
            if artifact_id is None:
                return DeploymentStatus(
                    environment="github",
                    status="FAILED",
                    details=f"Artifact '{DEPLOY_ARTIFACT_NAME}' not found in run {run_id}.",
                )

            try:
                tar_path = await gh.download_artifact(artifact_id, tar_path)
            except Exception as e:
                log.error(f"DevOps: artifact download failed ({e})")
                return DeploymentStatus(environment="github", status="FAILED", details=str(e))

        details = (
            f"Image saved to {tar_path}.\n"
            f"  1. Load:  docker load -i {tar_path}\n"
            f"  2. Run:   docker run --rm -p 8000:8000 app:deploy\n"
            f"  3. Hit:   curl http://localhost:8000/  (adjust port to whatever the Dockerfile EXPOSEs)"
        )
        log.info(f"DevOps: deployment ready —\n{details}")
        return DeploymentStatus(environment="local", status="SUCCESS", details=details)
