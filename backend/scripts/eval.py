"""End-to-end evaluation runner.

Runs the reference suite against the workflow in local OR integrated mode,
captures per-run metrics, and appends each run to a CSV the moment it
finishes — so a rate limit, a network hiccup or a manual ctrl-C does not
lose the runs that already completed.

Two ways to invoke:

  1. Single-shot (recommended for one-at-a-time pacing):
       poetry run python scripts/eval.py --task t1 --run 1
       poetry run python scripts/eval.py --task t1 --run 2     # appends
       poetry run python scripts/eval.py --task t3 --run 1     # appends

  2. Batch:
       poetry run python scripts/eval.py --tasks t1 t2 --runs 3
     Each completed (task, run) is appended immediately; if the process
     crashes mid-batch, the completed rows are already on disk.

The default CSV path is `runs/eval-multi.csv` (stable, not timestamped).
Override with --out if you want a separate file per session.
"""

import argparse
import asyncio
import csv
import os
import shutil
import sys
import time
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = THIS_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from agent_framework import FileCheckpointStorage  # noqa: E402

from agents import Developer, DevOps, End, HumanGate, ProductOwner, QAEngineer, Reviewer, SandboxPlanner  # noqa: E402
from agents.orchestration import BacklogManager  # noqa: E402
from config import CHECKPOINT_DIR, CODER_MODEL, openai_client, repo  # noqa: E402
from memory import ProjectMemory  # noqa: E402
from models import Backlog, DeploymentStatus, HitlRequest  # noqa: E402
from tests.llm._e2e_drive import auto_decide  # noqa: E402
from tracing import setup_observability  # noqa: E402
from workflow import build_sdlc_workflow  # noqa: E402

# Wire OpenTelemetry → Langfuse for every eval run. Without this the runner
# bypasses stream_sdlc_workflow (which normally calls setup_observability)
# and traces are silently dropped.
setup_observability()

REFERENCE_TASKS: dict[str, str] = {
    # Simple tier — single resource, minimal logic
    "t1": ("Create a FastAPI service exposing a single GET /hello endpoint that returns a JSON greeting."),
    "t2": (
        "Create a FastAPI service with a POST /calculate endpoint that accepts "
        "two operands and an operator (+, -, *, /) and returns the numeric result. "
        "Validate inputs and return a 400 error on division by zero."
    ),
    # Intermediate tier — multi-resource, simple business rules
    "t3": "Create a simple Todo API with FastAPI. Support create, list, get, update, and delete.",
    "t4": (
        "Create a Notes API with FastAPI. Notes have a title, body and tags; "
        "support tag-based filtering and a /notes/search?q= full-text search endpoint."
    ),
    # Mature tier — state machines, history, multi-resource invariants
    "t5": (
        "Create a workflow-driven task management API with FastAPI, supporting task states, "
        "history tracking, and rule-based transitions."
    ),
    "t6": (
        "Create an issue-tracker API with FastAPI: issues with assignments and comments, "
        "and a state machine (open -> in-progress -> resolved -> closed) with role-based "
        "transitions (only the assignee may resolve; only an admin may close)."
    ),
}


@dataclass
class RunRecord:
    task: str
    mode: str
    run: int
    project_name: str
    started_at: float
    duration_s: float
    stories_generated: int
    successful_deploys: int
    skipped_stories: int
    failed_deploys: int
    aborted: bool
    hitl_count: int
    handoffs: int = 0
    mean_handoff_s: float = 0.0
    max_handoff_s: float = 0.0
    hitl_choices: list[str] = field(default_factory=list)
    per_executor_s: dict[str, float] = field(default_factory=dict)
    deployed_files: int = 0
    errors: list[str] = field(default_factory=list)


def _build_workflow(project_name: str, mode: str):
    repo_name = project_name if mode == "integrated" else None
    client = openai_client()
    coder_client = openai_client(model=CODER_MODEL)
    memory = ProjectMemory(project_name=project_name, mode=mode)

    product_owner = ProductOwner(client=client, memory=memory)
    manager = BacklogManager()
    developer = Developer(client=coder_client, memory=memory, repo_name=repo_name)
    reviewer = Reviewer(client=client, memory=memory, repo_name=repo_name)
    planner = SandboxPlanner(client=client)
    qa = QAEngineer(client=client, planner=planner, repo_name=repo_name)
    devops = DevOps(memory=memory, client=client, repo_name=repo_name)
    human_gate = HumanGate()
    end = End(project_name=project_name, repo=repo)

    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    return build_sdlc_workflow(
        devops=devops,
        product_owner=product_owner,
        manager=manager,
        developer=developer,
        reviewer=reviewer,
        qa=qa,
        human_gate=human_gate,
        end=end,
        checkpoint_storage=FileCheckpointStorage(str(CHECKPOINT_DIR)),
    )


async def _run_once(task_id: str, run_index: int, mode: str, project_name: str | None = None) -> RunRecord:
    if project_name is None:
        suffix = uuid.uuid4().hex[:8]
        # In integrated mode the project name doubles as the GitHub repo name,
        # so it must be a valid slug.
        project_name = f"eval-{task_id}-{suffix}"
    workflow = _build_workflow(project_name, mode)
    record = RunRecord(
        task=task_id,
        mode=mode,
        run=run_index,
        project_name=project_name,
        started_at=time.time(),
        duration_s=0.0,
        stories_generated=0,
        successful_deploys=0,
        skipped_stories=0,
        failed_deploys=0,
        aborted=False,
        hitl_count=0,
    )

    handoff_times: list[float] = []
    executor_started_at: dict[str, float] = {}

    async def consume(stream) -> dict:
        responses: dict = {}
        prev_completed_at: float | None = None
        async for event in stream:
            now = time.monotonic()
            if event.type == "executor_invoked":
                executor_started_at[event.executor_id] = now
                if prev_completed_at is not None:
                    delta = now - prev_completed_at
                    handoff_times.append(delta)
                prev_completed_at = None
            elif event.type == "executor_completed":
                started = executor_started_at.pop(event.executor_id, None)
                if started is not None:
                    record.per_executor_s[event.executor_id] = record.per_executor_s.get(event.executor_id, 0.0) + (
                        now - started
                    )
                prev_completed_at = now
                payloads = event.data if isinstance(event.data, list) else [event.data]
                for p in payloads:
                    if isinstance(p, Backlog):
                        record.stories_generated = max(record.stories_generated, len(p.stories))
                    elif isinstance(p, DeploymentStatus):
                        if p.status == "SUCCESS":
                            record.successful_deploys += 1
                        elif p.status == "FAILED":
                            record.failed_deploys += 1
                        elif p.status == "SKIPPED":
                            record.skipped_stories += 1
                        elif p.status == "ABORTED":
                            record.aborted = True
            elif event.type == "request_info":
                req = event.data
                assert isinstance(req, HitlRequest)
                decision = auto_decide(req)
                record.hitl_count += 1
                record.hitl_choices.append(f"{req.agent}->{decision.label}")
                responses[event.request_id] = decision
            elif event.type == "error":
                record.errors.append(f"{event.executor_id}: {event.error}")
            elif event.type == "executor_failed":
                record.errors.append(f"{event.executor_id}: {getattr(event, 'error', '')}")
        return responses

    started = time.monotonic()
    try:
        pending = await consume(workflow.run(REFERENCE_TASKS[task_id], stream=True))
        while pending:
            pending = await consume(workflow.run(stream=True, responses=pending))
    except Exception as e:
        record.errors.append(f"runner: {type(e).__name__}: {e}")
    record.duration_s = round(time.monotonic() - started, 2)
    record.handoffs = len(handoff_times)
    if handoff_times:
        record.mean_handoff_s = round(sum(handoff_times) / len(handoff_times), 3)
        record.max_handoff_s = round(max(handoff_times), 3)

    main_dir = repo.main if hasattr(repo, "main") else None
    if main_dir and main_dir.exists():
        record.deployed_files = sum(1 for _ in main_dir.rglob("*") if _.is_file())

    return record


_FIELDNAMES: list[str] = list(RunRecord.__dataclass_fields__.keys())


def _serialise_row(record: RunRecord) -> dict:
    row = asdict(record)
    row["hitl_choices"] = "|".join(row["hitl_choices"])
    row["errors"] = "|".join(row["errors"])
    row["per_executor_s"] = ";".join(f"{k}={v:.2f}" for k, v in row["per_executor_s"].items())
    return row


def _append_record(record: RunRecord, out_path: Path) -> None:
    """Append a single record to the CSV. Writes the header on first row."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = out_path.exists() and out_path.stat().st_size > 0
    with out_path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerow(_serialise_row(record))


def _read_records(path: Path) -> list[RunRecord]:
    """Read previously-written records back as a list (for the summary)."""
    if not path.exists():
        return []
    out: list[RunRecord] = []
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                out.append(
                    RunRecord(
                        task=row["task"],
                        mode=row.get("mode", "local"),
                        run=int(row["run"]),
                        project_name=row["project_name"],
                        started_at=float(row["started_at"]),
                        duration_s=float(row["duration_s"]),
                        stories_generated=int(row["stories_generated"]),
                        successful_deploys=int(row["successful_deploys"]),
                        skipped_stories=int(row["skipped_stories"]),
                        failed_deploys=int(row["failed_deploys"]),
                        aborted=row["aborted"].lower() == "true",
                        hitl_count=int(row["hitl_count"]),
                        handoffs=int(row.get("handoffs", 0) or 0),
                        mean_handoff_s=float(row.get("mean_handoff_s", 0) or 0),
                        max_handoff_s=float(row.get("max_handoff_s", 0) or 0),
                    )
                )
            except (KeyError, ValueError):
                # Best-effort: skip malformed rows so summary still works.
                pass
    return out


def _print_summary(records: Iterable[RunRecord]) -> None:
    by_task: dict[str, list[RunRecord]] = {}
    for r in records:
        by_task.setdefault(r.task, []).append(r)
    print("\n=== summary ===")
    print(f"{'task':<6} {'runs':>4} {'mean_s':>8} {'mean_stories':>13} {'mean_success':>13} {'mean_hitl':>10}")
    for task, rs in sorted(by_task.items()):
        n = len(rs)
        ms = sum(r.duration_s for r in rs) / n
        st = sum(r.stories_generated for r in rs) / n
        su = sum(r.successful_deploys for r in rs) / n
        hi = sum(r.hitl_count for r in rs) / n
        print(f"{task:<6} {n:>4} {ms:>8.1f} {st:>13.1f} {su:>13.1f} {hi:>10.1f}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", help="Run a single task (use with --run). Mutually exclusive with --tasks.")
    parser.add_argument(
        "--run",
        type=int,
        help="Run number for single-task mode. Use a fresh number each invocation if you want a separate row.",
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        default=None,
        help="Batch mode: run all of these tasks for --runs repeats each.",
    )
    parser.add_argument("--runs", type=int, default=3, help="Repeats per task in batch mode.")
    parser.add_argument("--mode", choices=["local", "integrated"], default="local")
    parser.add_argument(
        "--project-name",
        default=None,
        help=(
            "Override the auto-generated project name. Only valid with --task. "
            "Useful in integrated mode if you want to pre-create the GitHub repo "
            "to work around the DevOps configure flow."
        ),
    )
    parser.add_argument(
        "--out",
        default="runs/eval-multi.csv",
        help="CSV path; rows are appended (header written on first row).",
    )
    args = parser.parse_args()

    if args.task and args.tasks:
        sys.exit("Use either --task (single) or --tasks (batch), not both.")
    if args.task and args.run is None:
        sys.exit("--task requires --run.")
    if args.project_name and not args.task:
        sys.exit("--project-name is only valid with --task.")

    if args.mode == "integrated" and not (os.getenv("GITHUB_TOKEN") and os.getenv("GITHUB_OWNER")):
        sys.exit("integrated mode requires GITHUB_TOKEN and GITHUB_OWNER in the environment.")

    out = Path(args.out)

    plan: list[tuple[str, int]] = []
    if args.task:
        if args.task not in REFERENCE_TASKS:
            sys.exit(f"unknown task '{args.task}', expected one of {sorted(REFERENCE_TASKS)}")
        plan = [(args.task, args.run)]
    else:
        tasks = args.tasks or list(REFERENCE_TASKS.keys())
        for t in tasks:
            if t not in REFERENCE_TASKS:
                sys.exit(f"unknown task '{t}', expected one of {sorted(REFERENCE_TASKS)}")
        plan = [(t, i) for t in tasks for i in range(1, args.runs + 1)]

    print(f"runs file: {out.resolve()}")
    print(f"plan: {len(plan)} run(s) — {plan}")

    for task_id, run_index in plan:
        print(f"\n>>> {task_id} run {run_index} ({args.mode})")
        if args.mode == "local":
            _wipe_repo_main()
        try:
            rec = await _run_once(task_id, run_index, args.mode, project_name=args.project_name)
        except KeyboardInterrupt:
            print(f"<<< interrupted before {task_id}/{run_index} completed; exiting.")
            raise
        _append_record(rec, out)
        print(
            f"<<< {task_id} run {run_index}: {rec.duration_s:.0f}s, "
            f"{rec.stories_generated} stories, "
            f"{rec.successful_deploys} success / {rec.skipped_stories} skipped / "
            f"{rec.failed_deploys} failed, hitl={rec.hitl_count}"
        )

    print(f"\nappended {len(plan)} record(s); CSV now has {len(_read_records(out))} row(s).")
    _print_summary(_read_records(out))


def _wipe_repo_main() -> None:
    """Reset the local repo between runs so structural-equivalence
    measurements aren't contaminated by the previous run's commits."""
    main_dir = getattr(repo, "main", None)
    if main_dir and main_dir.exists():
        for child in main_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)


if __name__ == "__main__":
    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY not set — copy backend/.env into the environment first.")
    asyncio.run(main())
