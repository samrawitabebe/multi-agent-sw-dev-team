"""Single-agent baseline runner.

Runs the same reference tasks as ``scripts/eval.py`` but against a *single*
LLM-driven developer with no Reviewer, no QA verdict gate and no Backlog
Manager. The single agent receives the project goal and the project
constitution, produces a full CodeIncrement in one structured-output call,
applies it to the local repo, runs the QA Docker sandbox, and (on sandbox
failure) re-runs the agent with the failure as feedback up to
``MAX_ATTEMPTS`` times.

Same invocation patterns as ``eval.py``:

  Single-shot:
      poetry run python scripts/eval_single_agent.py --task t1 --run 1

  Batch:
      poetry run python scripts/eval_single_agent.py --tasks t1 t2 --runs 3

Each completed (task, run) is appended to ``runs/eval-single.csv``
immediately, so a rate-limit or a manual ctrl-C does not lose previous
runs.
"""

import argparse
import asyncio
import csv
import os
import shutil
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = THIS_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from agent_framework import Agent  # noqa: E402

from agents.sandbox_planner import SandboxPlanner  # noqa: E402
from config import CODER_MODEL, openai_client, repo  # noqa: E402
from models import CodeIncrement  # noqa: E402
from sandbox.executor import DockerSandbox  # noqa: E402
from scripts.eval import REFERENCE_TASKS  # noqa: E402
from standards_store import resolve_path as resolve_standards_path  # noqa: E402
from tracing import setup_observability  # noqa: E402

# Wire OpenTelemetry → Langfuse, as in scripts/eval.py.
setup_observability()

MAX_ATTEMPTS = 3

SINGLE_AGENT_INSTRUCTIONS = """\
You are the sole developer for a project. There is no separate reviewer,
QA engineer or backlog manager — your output is what ships to production.
Strictly emit a CodeIncrement JSON object whose `patch.added` map covers
every file your project requires (source, tests, dependency manifest,
configuration). The system will run your project in an isolated Docker
sandbox and either accept or reject it; if rejected, you will be invoked
again with the failure details and you must produce a revised version.
"""

SINGLE_AGENT_PROMPT_TEMPLATE = """\
Project goal:
{goal}

Project constitution (follow strictly):
{constitution}

{feedback_section}
Produce the full project as a CodeIncrement now. Every file's content
must be the complete UTF-8 source — empty strings or placeholder values
mean an empty file is committed and the build will fail.
"""


@dataclass
class BaselineRecord:
    task: str
    run: int
    project_name: str
    started_at: float
    duration_s: float
    attempts: int
    succeeded: bool
    deployed_files: int = 0
    failure_reason: str = ""
    errors: list[str] = field(default_factory=list)


def _wipe_repo_main() -> None:
    main_dir = getattr(repo, "main", None)
    if main_dir and main_dir.exists():
        for child in main_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)


def _load_constitution() -> str:
    path = resolve_standards_path(None)
    return path.read_text(encoding="utf-8") if path.exists() else ""


async def _run_once(task_id: str, run_index: int) -> BaselineRecord:
    project_name = f"single-{task_id}-{uuid.uuid4().hex[:8]}"
    constitution = _load_constitution() or "(no project constitution provided)"

    client = openai_client(model=CODER_MODEL)
    agent = Agent(
        name="SingleAgentDeveloper",
        instructions=SINGLE_AGENT_INSTRUCTIONS,
        client=client,
    )
    planner = SandboxPlanner(client=openai_client())
    sandbox = DockerSandbox(planner=planner)

    record = BaselineRecord(
        task=task_id,
        run=run_index,
        project_name=project_name,
        started_at=time.time(),
        duration_s=0.0,
        attempts=0,
        succeeded=False,
    )
    feedback_history: list[str] = []
    started = time.monotonic()

    for attempt in range(1, MAX_ATTEMPTS + 1):
        record.attempts = attempt
        feedback_section = ""
        if feedback_history:
            feedback_section = f"Prior attempt(s) failed:\n{feedback_history[-1]}\n"
        prompt = SINGLE_AGENT_PROMPT_TEMPLATE.format(
            goal=REFERENCE_TASKS[task_id],
            constitution=constitution,
            feedback_section=feedback_section,
        )
        try:
            response = await asyncio.wait_for(
                agent.run(prompt, options={"response_format": CodeIncrement}),
                timeout=300.0,
            )
        except asyncio.TimeoutError:
            feedback_history.append("LLM call timed out after 300 seconds.")
            record.failure_reason = "timeout"
            continue
        except Exception as e:
            feedback_history.append(f"LLM call failed: {type(e).__name__}: {e}")
            record.failure_reason = f"{type(e).__name__}"
            record.errors.append(record.failure_reason)
            continue

        artifact = response.value
        if not isinstance(artifact, CodeIncrement) or not artifact.patch.added:
            feedback_history.append("LLM produced no parseable CodeIncrement or empty patch.")
            record.failure_reason = "no-output"
            continue

        _wipe_repo_main()
        repo.commit(artifact.patch, story_title=f"single-agent attempt {attempt}")
        tree = repo.read_main_tree()

        try:
            execution = await sandbox.run(tree=tree, acceptance_criteria=[])
        except Exception as e:
            feedback_history.append(f"Sandbox crashed: {type(e).__name__}: {e}")
            record.failure_reason = "sandbox-crash"
            record.errors.append(str(e)[:200])
            continue

        if execution.success:
            record.succeeded = True
            record.failure_reason = ""
            break

        failure_text = (
            f"Sandbox rejected the project (exit {execution.exit_code}).\n"
            f"Test output (tail):\n{execution.test_output[-1500:]}\n"
            f"Smoke output (tail):\n{execution.smoke_output[-500:]}"
        )
        feedback_history.append(failure_text)
        record.failure_reason = f"sandbox-rejected (exit {execution.exit_code})"

    record.duration_s = round(time.monotonic() - started, 2)
    main_dir = getattr(repo, "main", None)
    if main_dir and main_dir.exists():
        record.deployed_files = sum(1 for _ in main_dir.rglob("*") if _.is_file())
    return record


_FIELDNAMES: list[str] = list(BaselineRecord.__dataclass_fields__.keys())


def _serialise_row(record: BaselineRecord) -> dict:
    row = asdict(record)
    row["errors"] = "|".join(row["errors"])
    return row


def _append_record(record: BaselineRecord, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = out_path.exists() and out_path.stat().st_size > 0
    with out_path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerow(_serialise_row(record))


def _read_records(path: Path) -> list[BaselineRecord]:
    if not path.exists():
        return []
    out: list[BaselineRecord] = []
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                out.append(
                    BaselineRecord(
                        task=row["task"],
                        run=int(row["run"]),
                        project_name=row["project_name"],
                        started_at=float(row["started_at"]),
                        duration_s=float(row["duration_s"]),
                        attempts=int(row["attempts"]),
                        succeeded=row["succeeded"].lower() == "true",
                        deployed_files=int(row.get("deployed_files", 0) or 0),
                        failure_reason=row.get("failure_reason", ""),
                    )
                )
            except (KeyError, ValueError):
                pass
    return out


def _print_summary(records: list[BaselineRecord]) -> None:
    by_task: dict[str, list[BaselineRecord]] = {}
    for r in records:
        by_task.setdefault(r.task, []).append(r)
    print("\n=== single-agent baseline summary ===")
    print(f"{'task':<6} {'runs':>4} {'mean_s':>8} {'success':>9} {'mean_attempts':>13}")
    for task, rs in sorted(by_task.items()):
        n = len(rs)
        ms = sum(r.duration_s for r in rs) / n
        success_rate = sum(1 for r in rs if r.succeeded) / n
        attempts = sum(r.attempts for r in rs) / n
        print(f"{task:<6} {n:>4} {ms:>8.1f} {success_rate:>9.2f} {attempts:>13.1f}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", help="Run a single task (use with --run). Mutually exclusive with --tasks.")
    parser.add_argument("--run", type=int, help="Run number for single-task mode.")
    parser.add_argument(
        "--tasks",
        nargs="+",
        default=None,
        help="Batch mode: run all of these tasks for --runs repeats each.",
    )
    parser.add_argument("--runs", type=int, default=3, help="Repeats per task in batch mode.")
    parser.add_argument(
        "--out",
        default="runs/eval-single.csv",
        help="CSV path; rows are appended (header written on first row).",
    )
    args = parser.parse_args()

    if args.task and args.tasks:
        sys.exit("Use either --task (single) or --tasks (batch), not both.")
    if args.task and args.run is None:
        sys.exit("--task requires --run.")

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
        print(f"\n>>> single-agent {task_id} run {run_index}")
        try:
            rec = await _run_once(task_id, run_index)
        except KeyboardInterrupt:
            print(f"<<< interrupted before {task_id}/{run_index} completed; exiting.")
            raise
        _append_record(rec, out)
        print(
            f"<<< {task_id} run {run_index}: {rec.duration_s:.0f}s, "
            f"attempts={rec.attempts}, "
            f"{'SUCCESS' if rec.succeeded else 'FAIL: ' + rec.failure_reason}"
        )

    print(f"\nappended {len(plan)} record(s); CSV now has {len(_read_records(out))} row(s).")
    _print_summary(_read_records(out))


if __name__ == "__main__":
    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY not set — copy backend/.env into the environment first.")
    asyncio.run(main())
