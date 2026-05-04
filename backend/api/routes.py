import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse

import standards_store
from api import runs
from api.schemas import HitlSubmission, StandardsBody, StandardsResponse, StartRunRequest, StartRunResponse
from config import DEPLOY_DIR, GITHUB_OWNER
from utils.text import slug


def _github_url(mode: str, project_name: str) -> str | None:
    if mode != "integrated" or not GITHUB_OWNER:
        return None
    return f"https://github.com/{GITHUB_OWNER}/{project_name}"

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
        "github_url": _github_url(run.mode, run.project_name),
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


@router.get("/projects/{project}/artifacts")
async def get_artifacts(project: str) -> dict:
    project_slug = slug(project)
    tar_path = DEPLOY_DIR / f"{project_slug}.tar"
    report_path = DEPLOY_DIR / f"{project_slug}-REPORT.md"
    return {
        "project": project,
        "report": report_path.read_text(encoding="utf-8") if report_path.exists() else None,
        "tar": {
            "available": tar_path.exists(),
            "size": tar_path.stat().st_size if tar_path.exists() else 0,
            "url": f"/api/projects/{project}/tar" if tar_path.exists() else None,
        },
    }


@router.get("/projects/{project}/tar")
async def download_tar(project: str) -> FileResponse:
    project_slug = slug(project)
    tar_path = DEPLOY_DIR / f"{project_slug}.tar"
    if not tar_path.exists():
        raise HTTPException(status_code=404, detail=f"No tar built for project '{project}'.")
    return FileResponse(
        path=tar_path,
        media_type="application/x-tar",
        filename=f"{project_slug}.tar",
    )
