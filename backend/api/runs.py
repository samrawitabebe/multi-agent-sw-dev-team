import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from models import HitlDecision, HitlRequest
from tracing import langfuse_trace_url
from utils.logging import log
from workflow import stream_sdlc_workflow

_active_run: "Run | None" = None


class _RunLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        run = _active_run
        if run is None or record.levelno < logging.INFO:
            return
        try:
            run.queue.put_nowait(
                {
                    "type": "log",
                    "ts": time.time(),
                    "module": getattr(record, "filename", "") or record.name,
                    "level": record.levelname.lower(),
                    "message": record.getMessage(),
                }
            )
        except Exception:
            pass


log.addHandler(_RunLogHandler())


@dataclass
class _PendingHitl:
    request: "HitlRequest"
    future: asyncio.Future


@dataclass
class Run:
    id: str
    project_name: str
    requirement: str
    mode: str
    session_id: str
    trace_url: str | None
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    pending_hitl: dict[str, _PendingHitl] = field(default_factory=dict)
    task: asyncio.Task | None = None
    finished: bool = False


_runs: dict[str, Run] = {}


def get(run_id: str) -> Run | None:
    return _runs.get(run_id)


def start(project_name: str, requirement: str, mode: str) -> Run:
    run_id = uuid.uuid4().hex[:12]
    session_id = str(uuid.uuid4())
    run = Run(
        id=run_id,
        project_name=project_name,
        requirement=requirement,
        mode=mode,
        session_id=session_id,
        trace_url=None,
    )
    _runs[run_id] = run
    run.task = asyncio.create_task(_drive_run(run))
    return run


async def submit_hitl(
    run: Run,
    request_id: str,
    *,
    label: str,
    choice: int,
    guidance: str | None,
) -> bool:
    pending = run.pending_hitl.pop(request_id, None)
    if pending is None or pending.future.done():
        return False
    decision = HitlDecision(
        return_to=pending.request.return_to,
        agent=pending.request.agent,
        reason=pending.request.reason,
        choice=choice,
        label=label,
        guidance=guidance,
    )
    pending.future.set_result(decision)
    return True


async def subscribe(run: Run) -> AsyncIterator[dict]:
    while True:
        event = await run.queue.get()
        if event is None:
            return
        yield event


async def _drive_run(run: Run) -> None:
    async def resolver(req: HitlRequest) -> HitlDecision:
        request_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        run.pending_hitl[request_id] = _PendingHitl(request=req, future=fut)
        await run.queue.put(
            {
                "type": "hitl_request",
                "ts": time.time(),
                "request_id": request_id,
                "agent": req.agent,
                "return_to": req.return_to,
                "reason": req.reason,
                "blocks": [b.model_dump() for b in req.blocks],
                "options": [opt.model_dump() for opt in req.options],
                "guidance_prompt": req.guidance_prompt,
            }
        )
        decision = await fut
        return decision

    def on_trace(trace_id: str) -> None:
        run.trace_url = langfuse_trace_url(trace_id)
        if run.trace_url:
            try:
                run.queue.put_nowait({"type": "trace_ready", "ts": time.time(), "trace_url": run.trace_url})
            except Exception:
                pass

    global _active_run
    _active_run = run
    try:
        async for event in stream_sdlc_workflow(
            run.requirement,
            run.project_name,
            mode=run.mode,
            session_id=run.session_id,
            on_trace=on_trace,
            hitl_resolver=resolver,  # type: ignore[arg-type]
        ):
            await run.queue.put(_serialise_event(event))
        await run.queue.put({"type": "done", "ts": time.time()})
    except Exception as e:
        log.error(f"Run {run.id} failed: {e}", exc_info=True)
        await run.queue.put({"type": "error", "message": str(e), "ts": time.time()})
    finally:
        if _active_run is run:
            _active_run = None
        run.finished = True
        await run.queue.put(None)


def _serialise_event(event) -> dict:
    base: dict = {
        "type": event.type,
        "ts": time.time(),
        "executor_id": getattr(event, "executor_id", None),
    }
    if event.type == "executor_completed":
        base["data"] = _format_data(getattr(event, "data", None))
    elif event.type in ("error", "executor_failed"):
        base["error"] = str(getattr(event, "error", ""))
    elif event.type == "warning":
        base["message"] = str(getattr(event, "message", ""))
    return base


def _format_data(data: object, max_len: int = 4000) -> str:
    """Truncate at 4000 chars by default — enough to surface the full
    ReviewerFeedback / QAFeedback message without flooding the SSE stream
    on large patches."""
    text = repr(data)
    return text if len(text) <= max_len else text[: max_len - 3] + "..."
