import json

from fastapi import APIRouter, HTTPException
from sse_starlette.sse import EventSourceResponse

import standards_store
from api import runs
from api.schemas import HitlSubmission, StandardsBody, StandardsResponse, StartRunRequest, StartRunResponse

router = APIRouter(prefix="/api")


@router.post("/runs", response_model=StartRunResponse)
async def start_run(req: StartRunRequest) -> StartRunResponse:
    run = runs.start(project_name=req.project_name, requirement=req.requirement, mode=req.mode)
    return StartRunResponse(run_id=run.id)


@router.get("/runs/{run_id}")
async def get_run(run_id: str) -> dict:
    run = runs.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    return {
        "run_id": run.id,
        "project_name": run.project_name,
        "requirement": run.requirement,
        "mode": run.mode,
        "session_id": run.session_id,
        "trace_url": run.trace_url,
        "finished": run.finished,
    }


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
    accepted = await runs.submit_hitl(
        run,
        body.request_id,
        label=body.label,
        choice=body.choice,
        guidance=body.guidance,
    )
    if not accepted:
        raise HTTPException(status_code=409, detail="HITL request not pending or already resolved.")
    return {"status": "accepted"}


@router.get("/standards", response_model=StandardsResponse)
async def get_standards(project: str | None = None) -> StandardsResponse:
    content, scope = standards_store.read(project)
    return StandardsResponse(content=content, scope=scope, project=project)


@router.put("/standards", response_model=StandardsResponse)
async def put_standards(body: StandardsBody, project: str | None = None) -> StandardsResponse:
    standards_store.write(project, body.content)
    return StandardsResponse(content=body.content, scope="project" if project else "default", project=project)
