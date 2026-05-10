import json

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse

import standards_store
from api import runs
from api.schemas import HitlSubmission, StandardsBody, StandardsResponse, StartRunRequest, StartRunResponse
from config import DEFAULT_STANDARDS_FILE, DEPLOY_DIR, GITHUB_OWNER, GITHUB_TOKEN, STANDARDS_DIR
from utils.text import slug


def _github_url(mode: str, project_name: str) -> str | None:
    if mode != "integrated" or not GITHUB_OWNER:
        return None
    return f"https://github.com/{GITHUB_OWNER}/{project_name}"


async def _github_repo_exists(owner: str, repo: str) -> bool | None:
    """Check whether OWNER/REPO exists. None on unknown (network/auth error)."""
    if not GITHUB_TOKEN:
        return None
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            r = await c.get(
                f"https://api.github.com/repos/{owner}/{repo}",
                headers={
                    "Authorization": f"Bearer {GITHUB_TOKEN}",
                    "Accept": "application/vnd.github+json",
                },
            )
        if r.status_code == 200:
            return True
        if r.status_code == 404:
            return False
        return None
    except Exception:
        return None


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
    # The project is "initialised" — and therefore locked — as soon as it has
    # its own project-specific standards file. This is mem0-independent so
    # the lock works in eval runs and offline environments too.
    locked = bool(project) and scope == "project"
    return StandardsResponse(content=content, scope=scope, project=project, locked=locked)


@router.put("/standards", response_model=StandardsResponse)
async def put_standards(body: StandardsBody, project: str | None = None) -> StandardsResponse:
    if project:
        _, existing_scope = standards_store.read(project)
        if existing_scope == "project":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Project constitution is locked once the project has been initialised. "
                    "Start a new project to use different standards."
                ),
            )
    standards_store.write(project, body.content)
    return StandardsResponse(
        content=body.content,
        scope="project" if project else "default",
        project=project,
        locked=bool(project),
    )


@router.get("/projects")
async def list_projects() -> dict:
    """Project names we have local artifacts for. Sourced from
    standards/<slug>.md and deploy/<slug>-REPORT.md."""
    names: set[str] = set()
    if STANDARDS_DIR.exists():
        for p in STANDARDS_DIR.glob("*.md"):
            if p.name != DEFAULT_STANDARDS_FILE:
                names.add(p.stem)
    if DEPLOY_DIR.exists():
        for p in DEPLOY_DIR.glob("*-REPORT.md"):
            names.add(p.stem.removesuffix("-REPORT"))
    return {"projects": sorted(names)}


@router.get("/projects/{project}/check")
async def check_project(project: str, mode: str = "local") -> dict:
    project_slug = slug(project)
    has_local = (STANDARDS_DIR / f"{project_slug}.md").exists() or (DEPLOY_DIR / f"{project_slug}-REPORT.md").exists()
    github_exists: bool | None = None
    if mode == "integrated" and GITHUB_OWNER:
        github_exists = await _github_repo_exists(GITHUB_OWNER, project)
    return {
        "project": project,
        "has_local": has_local,
        "github_exists": github_exists,
    }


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
