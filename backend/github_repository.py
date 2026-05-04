"""GitHub repository gateway — owns all MCP-driven (and ancillary) GitHub
operations so agents and tests don't have to repeat MCP plumbing.

Use as an async context manager:

    async with GithubRepository(owner, repo_name, role="devops") as gh:
        await gh.trigger_workflow("deploy.yml")
        run_id = await gh.wait_for_run_completion("deploy.yml")
        ...
"""

import asyncio
import base64
import json
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx

from config import GITHUB_TOKEN

# Skip noisy / non-source paths so a cloned tree stays small.
_TREE_SKIP_DIRS = {".git", ".github", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache"}
_TREE_MAX_BYTES = 1_000_000  # 1 MB per file is plenty for source code


def _unwrap_mcp(result: Any) -> Any:
    """Decode an MCP tool result into plain Python (dict / list / str)."""
    if isinstance(result, list):
        texts = [getattr(item, "text", item) for item in result]
        if all(isinstance(t, str) for t in texts):
            joined = "".join(texts)
            try:
                return json.loads(joined)
            except json.JSONDecodeError:
                return joined
        return result
    if hasattr(result, "text"):
        try:
            return json.loads(result.text)
        except (json.JSONDecodeError, TypeError):
            return result.text
    if isinstance(result, str):
        try:
            return json.loads(result)
        except json.JSONDecodeError:
            return result
    return result


async def clone_repo(owner: str, repo_name: str, token: str) -> dict[str, str]:
    """Shallow-clone a repo's main branch and return {relative_path: text_content}.

    Uses the local git binary for speed. The token is injected into the URL
    only and is never passed as a command-line argument or logged.
    Raises RuntimeError if git clone fails.
    """
    url = f"https://x-access-token:{token}@github.com/{owner}/{repo_name}.git"
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        proc = await asyncio.create_subprocess_exec(
            "git",
            "clone",
            "--depth=1",
            "--branch",
            "main",
            "--single-branch",
            url,
            str(tmp_path / "src"),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"git clone failed:\n{stdout.decode(errors='replace')}")
        return _read_tree(tmp_path / "src")


def _read_tree(root: Path) -> dict[str, str]:
    tree: dict[str, str] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in _TREE_SKIP_DIRS for part in path.parts):
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > _TREE_MAX_BYTES:
            continue
        try:
            tree[str(path.relative_to(root))] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
    return tree


class GithubRepository:
    """Async context manager wrapping the GitHub MCP toolset for one repo.

    Construct once per (owner, repo, role) — typically as an attribute on an
    agent — and re-enter the context for each operation. The token is held on
    the instance so callers don't have to thread it through every method.
    """

    def __init__(
        self,
        owner: str,
        repo_name: str,
        role: str = "devops",
        token: str | None = None,
    ) -> None:
        if token is None:
            token = GITHUB_TOKEN
        if not token:
            raise RuntimeError(
                "GithubRepository requires a GitHub token (set GITHUB_TOKEN in env or pass token= explicitly)."
            )
        self.owner = owner
        self.repo_name = repo_name
        self._role = role
        self._token = token
        self._tool: Any = None
        self._tool_cm: Any = None

    async def __aenter__(self) -> "GithubRepository":
        from tools.mcp_tools import github_mcp_tool

        self._tool_cm = github_mcp_tool(self._role)
        self._tool = await self._tool_cm.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._tool_cm is not None:
            await self._tool_cm.__aexit__(exc_type, exc, tb)
            self._tool_cm = None
            self._tool = None

    async def trigger_workflow(self, workflow_id: str, ref: str = "main") -> None:
        await self._tool.call_tool(
            "actions_run_trigger",
            method="run_workflow",
            owner=self.owner,
            repo=self.repo_name,
            workflow_id=workflow_id,
            ref=ref,
        )

    async def wait_for_run_completion(
        self,
        workflow_id: str,
        branch: str = "main",
        poll_interval: int = 5,
        max_attempts: int = 60,
    ) -> int | None:
        """Poll list_workflow_runs for the most recent run on the given workflow.
        Return its id when status='completed' AND conclusion='success'.
        Return None on timeout, failure, or cancellation."""
        for _ in range(max_attempts):
            await asyncio.sleep(poll_interval)
            try:
                raw = await self._tool.call_tool(
                    "actions_list",
                    method="list_workflow_runs",
                    owner=self.owner,
                    repo=self.repo_name,
                    resource_id=workflow_id,
                    branch=branch,
                    perPage=1,
                )
            except Exception:
                continue
            data = _unwrap_mcp(raw)
            runs = data.get("workflow_runs") if isinstance(data, dict) else data
            if not runs:
                continue
            run = runs[0] if isinstance(runs, list) else runs
            if run.get("status") != "completed":
                continue
            if run.get("conclusion") != "success":
                return None
            return run.get("id")
        return None

    async def find_artifact(self, run_id: int, name: str) -> int | None:
        try:
            raw = await self._tool.call_tool(
                "actions_list",
                method="list_workflow_run_artifacts",
                owner=self.owner,
                repo=self.repo_name,
                resource_id=str(run_id),
            )
        except Exception:
            return None
        data = _unwrap_mcp(raw)
        artifacts = data.get("artifacts") if isinstance(data, dict) else data
        for art in artifacts or []:
            if art.get("name") == name:
                return art.get("id")
        return None

    async def download_artifact(self, artifact_id: int, dest_path: Path) -> Path:
        """Download a workflow artifact and extract the inner .tar to dest_path.

        GitHub Actions wraps every artifact in a zip; we unwrap it on disk.
        """
        raw = await self._tool.call_tool(
            "actions_get",
            method="download_workflow_run_artifact",
            owner=self.owner,
            repo=self.repo_name,
            resource_id=str(artifact_id),
        )
        payload = _unwrap_mcp(raw)

        zip_bytes: bytes | None = None
        if isinstance(payload, dict):
            url = payload.get("archive_download_url") or payload.get("download_url") or payload.get("url")
            if url and isinstance(url, str):
                zip_bytes = await self._http_download(url)
            elif "content" in payload and isinstance(payload["content"], str):
                zip_bytes = base64.b64decode(payload["content"])
        elif isinstance(payload, str) and payload.startswith("http"):
            zip_bytes = await self._http_download(payload)

        if zip_bytes is None:
            raise RuntimeError(f"Unrecognized artifact response shape: {type(payload).__name__}")

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(BytesIO(zip_bytes)) as zf:
            members = [n for n in zf.namelist() if n.endswith(".tar")]
            if not members:
                raise RuntimeError(f"Artifact zip contains no .tar file: {zf.namelist()}")
            with zf.open(members[0]) as src, dest_path.open("wb") as dst:
                dst.write(src.read())
        return dest_path

    async def list_open_prs(self, per_page: int = 1) -> list[dict]:
        raw = await self._tool.call_tool(
            "list_pull_requests",
            owner=self.owner,
            repo=self.repo_name,
            state="open",
            perPage=per_page,
        )
        data = _unwrap_mcp(raw)
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]
        return []

    async def get_pr(self, pr_number: int) -> dict:
        raw = await self._tool.call_tool(
            "pull_request_read",
            method="get",
            owner=self.owner,
            repo=self.repo_name,
            pullNumber=pr_number,
        )
        data = _unwrap_mcp(raw)
        return data if isinstance(data, dict) else {}

    async def get_pr_files(self, pr_number: int) -> list[dict]:
        raw = await self._tool.call_tool(
            "pull_request_read",
            method="get_files",
            owner=self.owner,
            repo=self.repo_name,
            pullNumber=pr_number,
        )
        data = _unwrap_mcp(raw)
        return data if isinstance(data, list) else []

    async def get_reviews(self, pr_number: int) -> list[dict]:
        raw = await self._tool.call_tool(
            "pull_request_read",
            method="get_reviews",
            owner=self.owner,
            repo=self.repo_name,
            pullNumber=pr_number,
        )
        data = _unwrap_mcp(raw)
        return data if isinstance(data, list) else []

    async def get_file_or_none(self, path: str, ref: str = "main") -> str | None:
        """Return file text content if it exists, None on 404 or any error."""
        try:
            raw = await self._tool.call_tool(
                "get_file_contents",
                owner=self.owner,
                repo=self.repo_name,
                path=path,
                ref=ref,
            )
        except Exception:
            return None
        data = _unwrap_mcp(raw)
        if isinstance(data, str):
            return data
        if isinstance(data, dict):
            content = data.get("content")
            if isinstance(content, str):
                try:
                    return base64.b64decode(content).decode("utf-8")
                except Exception:
                    return content
            for key in ("text", "decoded_content"):
                value = data.get(key)
                if isinstance(value, str):
                    return value
        return None

    async def push_file(self, path: str, content: str, branch: str, message: str) -> None:
        await self._tool.call_tool(
            "push_files",
            owner=self.owner,
            repo=self.repo_name,
            branch=branch,
            message=message,
            files=[{"path": path, "content": content}],
        )

    async def wait_for_pr_workflow_run(
        self,
        workflow_file: str,
        branch: str,
        poll_interval: int = 5,
        max_attempts: int = 60,
    ) -> tuple[str | None, int | None]:
        """Poll for the most recent run of `workflow_file` on `branch`. Return
        (conclusion, run_id) once the run reaches a terminal state, (None, None)
        on timeout. `conclusion` is GitHub's terminal status string —
        'success', 'failure', 'cancelled', 'timed_out', 'action_required', etc."""
        for _ in range(max_attempts):
            await asyncio.sleep(poll_interval)
            try:
                raw = await self._tool.call_tool(
                    "actions_list",
                    method="list_workflow_runs",
                    owner=self.owner,
                    repo=self.repo_name,
                    resource_id=workflow_file,
                    branch=branch,
                    perPage=1,
                )
            except Exception:
                continue
            data = _unwrap_mcp(raw)
            runs = data.get("workflow_runs") if isinstance(data, dict) else data
            if not runs:
                continue
            run = runs[0] if isinstance(runs, list) else runs
            if run.get("status") != "completed":
                continue
            return run.get("conclusion"), run.get("id")
        return None, None

    async def merge_pull_request(self, pr_number: int, merge_method: str = "squash") -> dict:
        raw = await self._tool.call_tool(
            "merge_pull_request",
            owner=self.owner,
            repo=self.repo_name,
            pullNumber=pr_number,
            merge_method=merge_method,
        )
        return _unwrap_mcp(raw) or {}

    async def _http_download(self, url: str) -> bytes:
        """Authenticated HTTP GET. Used to fetch artifact zips and other
        binary blobs that the MCP server returns as a redirect URL."""
        headers = {"Accept": "application/vnd.github+json"}
        if "github.com" in url:
            headers["Authorization"] = f"Bearer {self._token}"
        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            return resp.content
