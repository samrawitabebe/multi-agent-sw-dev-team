import asyncio

from agent_framework import Case, Default, FileCheckpointStorage, WorkflowBuilder

from agents.developer import Developer
from agents.devops import DevOps
from agents.human_gate import HumanGate
from agents.orchestration import BacklogManager, End
from agents.product_owner import ProductOwner
from agents.qa import QAEngineer
from agents.reviewer import Reviewer
from config import CHECKPOINT_DIR, SDLC_MODE, openai_chat_client, openai_coder_client
from memory import ProjectMemory
from models import DeploymentStatus, HitlDecision, HitlRequest, ReviewResult
from tracing import setup_observability, workflow_run_span
from utils import log

_BOLD = "\033[1m"
_CYAN = "\033[36m"
_YELLOW = "\033[33m"
_RED = "\033[31m"
_RESET = "\033[0m"
_LINE = "─" * 60


async def _terminal_hitl_prompt(request: HitlRequest) -> HitlDecision:
    print(f"\n{_BOLD}{_CYAN}{_LINE}{_RESET}")
    print(f"{_BOLD}{_CYAN} 👤 HUMAN REVIEW REQUIRED — {request.agent}{_RESET}")
    print(f"{_CYAN}{_LINE}{_RESET}")
    print(f" {_BOLD}Reason:{_RESET} {request.reason}")
    for key, value in request.context.items():
        display = str(value)
        if "\n" in display:
            print(f" {_BOLD}{key}:{_RESET}")
            for line in display.splitlines():
                print(f"   {line}")
        else:
            print(f" {_BOLD}{key}:{_RESET} {display}")
    print(f"{_CYAN}{_LINE}{_RESET}")
    for i, opt in enumerate(request.options, 1):
        print(f"  {_BOLD}[{i}]{_RESET} {_YELLOW}{opt.label}{_RESET} — {opt.description}")
    print(f"{_CYAN}{_LINE}{_RESET}")

    loop = asyncio.get_running_loop()
    while True:
        try:
            raw = await loop.run_in_executor(
                None, lambda: input(f" {_BOLD}Choice [1-{len(request.options)}]:{_RESET} ").strip()
            )
        except (EOFError, KeyboardInterrupt):
            print(f"\n{_YELLOW}[HITL] No input received — defaulting to option 1.{_RESET}")
            raw = "1"
        if raw.isdigit() and 1 <= int(raw) <= len(request.options):
            choice = int(raw)
            label = request.options[choice - 1].label
            guidance = None
            if request.guidance_prompt and "guidance" in label.lower():
                try:
                    guidance = await loop.run_in_executor(
                        None, lambda: input(f" {_BOLD}{request.guidance_prompt}:{_RESET} ").strip()
                    )
                except (EOFError, KeyboardInterrupt):
                    guidance = ""
            print(f"{_CYAN}{_LINE}{_RESET}")
            print(f" {_BOLD}Decision:{_RESET} [{choice}] {_YELLOW}{label}{_RESET}")
            if guidance:
                print(f" {_BOLD}Guidance:{_RESET} {guidance}")
            print(f"{_CYAN}{_LINE}{_RESET}\n")
            return HitlDecision(
                return_to=request.return_to,
                agent=request.agent,
                reason=request.reason,
                choice=choice,
                label=label,
                guidance=guidance,
            )
        print(f"  {_RED}Invalid choice. Enter a number between 1 and {len(request.options)}.{_RESET}")


async def run_sdlc_workflow(requirement: str, project_name: str):
    setup_observability()

    repo_name = project_name if SDLC_MODE == "integrated" else None
    if repo_name:
        log.info(f"Integrated mode — DevOps will configure '{repo_name}'.")
    else:
        log.info("Local mode — no external integrations.")

    client = openai_chat_client()
    developer_client = openai_coder_client()

    # Memory is scoped to the user-provided project name
    memory = ProjectMemory(project_name=project_name)

    product_owner = ProductOwner(client=client, memory=memory)
    manager = BacklogManager()
    developer = Developer(client=developer_client, memory=memory)
    reviewer = Reviewer(client=client, memory=memory)
    qa = QAEngineer(client=client)
    devops = DevOps(memory=memory, client=client, repo_name=repo_name)
    human_gate = HumanGate()
    end = End()

    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    checkpoint_storage = FileCheckpointStorage(str(CHECKPOINT_DIR))
    builder = WorkflowBuilder(start_executor=devops, checkpoint_storage=checkpoint_storage)

    builder.add_switch_case_edge_group(
        product_owner,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Default(target=manager),
        ],
    )

    builder.add_switch_case_edge_group(
        manager,
        [
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus) and res.status in ("COMPLETE", "ABORTED"),
                target=end,
            ),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        developer,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus),
                target=manager,
            ),
            Default(target=reviewer),
        ],
    )

    builder.add_switch_case_edge_group(
        reviewer,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus),
                target=manager,
            ),
            Case(condition=lambda res: isinstance(res, ReviewResult) and res.is_approved, target=qa),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        qa,
        [
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus),
                target=manager,
            ),
            Case(condition=lambda res: isinstance(res, ReviewResult) and res.is_approved, target=devops),
            Default(target=developer),
        ],
    )

    builder.add_switch_case_edge_group(
        devops,
        [
            Case(condition=lambda res: isinstance(res, str), target=product_owner),
            Case(condition=lambda res: isinstance(res, HitlRequest), target=human_gate),
            Case(
                condition=lambda res: isinstance(res, DeploymentStatus),
                target=manager,
            ),
            Default(target=developer),  # ReviewResult(rejected) goes back to developer
        ],
    )

    builder.add_switch_case_edge_group(
        human_gate,
        [
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "ProductOwner",
                target=product_owner,
            ),
            Case(
                condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "Developer", target=developer
            ),
            Case(condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "Reviewer", target=reviewer),
            Case(condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "QA", target=qa),
            Case(condition=lambda res: isinstance(res, HitlDecision) and res.return_to == "DevOps", target=devops),
            Default(target=end),
        ],
    )

    workflow = builder.build()

    log.info(f"Starting SDLC workflow for: '{requirement}' (project: '{project_name}')")

    async def _drain(stream) -> dict:
        responses = {}
        async for event in stream:
            if event.type == "executor_started":
                log.info(f"▶  {event.executor_id}")
            elif event.type == "executor_completed":
                log.info(f"✓  {event.executor_id} → {type(event.output).__name__}")
            elif event.type == "request_info":
                decision = await _terminal_hitl_prompt(event.data)
                responses[event.request_id] = decision
            elif event.type == "error":
                log.error(f"✗  {event.executor_id}: {event.error}")
        return responses

    with workflow_run_span():
        try:
            pending = await _drain(workflow.run(requirement, stream=True))
            while pending:
                pending = await _drain(workflow.run(stream=True, responses=pending))
            log.info("Workflow complete.")
        except Exception as e:
            log.error(f"Workflow failed: {e}", exc_info=True)


if __name__ == "__main__":
    REQUIREMENT = input("What do you want to build? ").strip()
    PROJECT_NAME = input("Project name (use the same name to continue an existing project): ").strip()

    asyncio.run(run_sdlc_workflow(requirement=REQUIREMENT, project_name=PROJECT_NAME))
