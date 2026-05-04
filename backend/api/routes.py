import json

from fastapi import APIRouter, HTTPException
from sse_starlette.sse import EventSourceResponse

from api import runs
from api.schemas import HitlSubmission, StartRunRequest, StartRunResponse
from models import HitlDecision

router = APIRouter(prefix="/api")


@router.post("/runs", response_model=StartRunResponse)
async def start_run(req: StartRunRequest) -> StartRunResponse:
    run = runs.start(project_name=req.project_name, requirement=req.requirement)
    return StartRunResponse(run_id=run.id)


@router.get("/runs/{run_id}/events")
async def stream_events(run_id: str) -> EventSourceResponse:
    run = runs.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")

    async def event_source():
        async for evt in runs.subscribe(run):
            yield {"data": json.dumps(evt)}

    return EventSourceResponse(event_source())


@router.post("/runs/{run_id}/hitl")
async def resolve_hitl(run_id: str, body: HitlSubmission) -> dict:
    run = runs.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    decision = HitlDecision(
        agent="",
        reason="",
        choice=body.choice,
        label=body.label,
        guidance=body.guidance,
    )
    accepted = await runs.submit_hitl(run, body.request_id, decision)
    if not accepted:
        raise HTTPException(status_code=409, detail="HITL request not pending or already resolved.")
    return {"status": "accepted"}
