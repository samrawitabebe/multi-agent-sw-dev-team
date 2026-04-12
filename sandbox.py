"""
DockerSandbox — runs generated code in an isolated Docker container.

RuntimeProfile  — one dataclass per language/runtime, encodes all language-
                  specific knowledge (detection, install, test, start, port,
                  route extraction). Adding a new language = adding one profile.

PROFILES        — ordered list of RuntimeProfile instances; first match wins.

DockerSandbox   — pure executor. Receives a profile + tree, runs two phases:
                  Phase 1: install deps + run test suite
                  Phase 2: start server + curl smoke tests

NThe Sandbox Planner agent determine docker_image / commands when the heuristics are insufficient.
Route extraction is always deterministic (regex over source code).

Extending to a new language (e.g. Java/Spring Boot):
  1. Define _java_* helper functions below.
  2. Add a RuntimeProfile entry to PROFILES.
"""

import asyncio
import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from pydantic import BaseModel, Field, field_validator

from models import ExecutionResult


TIMEOUT_PLAN = 30
TIMEOUT_INSTALL = 120
TIMEOUT_TESTS = 60
TIMEOUT_START = 15
TIMEOUT_SMOKE = 10

# ---------------------------------------------------------------------------
# Approved Docker images whitelist
# ---------------------------------------------------------------------------

APPROVED_IMAGES: set[str] = {
    "python:3.12-slim",
    "python:3.11-slim",
    "node:20-slim",
    "node:18-slim",
    "maven:3.9-eclipse-temurin-21-slim",
    "gradle:8-jdk21-alpine",
    "golang:1.22-alpine",
    "rust:1.77-slim",
}

_DEFAULT_IMAGE = "python:3.12-slim"


@dataclass
class RuntimeProfile:
    """
    Encapsulates everything the sandbox needs to know about a language/runtime.

    To add a new language:
      1. Implement the five helper functions (_install, _test, _start, _port, _routes).
      2. Add a RuntimeProfile instance to PROFILES.
      No other changes required anywhere in sandbox.py.
    """

    name: str
    docker_image: str
    # Filenames or glob patterns ("*.py") — first profile whose any entry
    # matches a key in the tree wins detection.
    detect_files: list[str]
    install_fn: Callable[[dict], str]  # shell install command or ""
    test_fn: Callable[[dict], str]  # shell test command or ""
    start_fn: Callable[[dict], str]  # shell server-start command or ""
    port_fn: Callable[[dict], int]  # server port
    routes_fn: Callable[[dict], list[tuple]]  # [(METHOD, "/raw/path"), ...]


def _py_install(tree: dict) -> str:
    if "requirements.txt" in tree:
        return "pip install -r requirements.txt -q"
    if "pyproject.toml" in tree:
        return "pip install -e . -q"
    return ""


def _py_test(tree: dict) -> str:
    has = any(
        f.startswith("test") or "/test" in f or f.endswith("_test.py") for f in tree
    )
    return "pytest -v --tb=short --no-header" if has else ""


def _py_start(tree: dict) -> str:
    for candidate in ["main.py", "app.py", "server.py", "api.py"]:
        if candidate in tree:
            c = tree[candidate]
            if "FastAPI" in c or "fastapi" in c:
                return f"uvicorn {candidate[:-3]}:app --host 0.0.0.0 --port 8000"
            if "Flask" in c or "flask" in c:
                return f"python {candidate}"
    return ""


def _py_port(tree: dict) -> int:
    for c in tree.values():
        m = re.search(r"port[=\s:]+(\d{4,5})", c, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return 8000


def _py_routes(tree: dict) -> list[tuple]:
    routes: list[tuple] = []
    seen: set = set()
    for content in tree.values():
        # FastAPI: @app.METHOD("path") or @router.METHOD("path")
        for m in re.finditer(
            r'@(?:app|router)\.(get|post|put|patch|delete)\s*\(\s*["\']([^"\']+)["\']',
            content,
            re.IGNORECASE,
        ):
            key = (m.group(1).upper(), m.group(2))
            if key not in seen:
                seen.add(key)
                routes.append(key)

        # Flask: @app.route("/path", methods=[...])
        for m in re.finditer(
            r'@(?:app|bp)\.route\s*\(\s*["\']([^"\']+)["\']'
            r"(?:.*?methods\s*=\s*\[([^\]]+)\])?",
            content,
            re.IGNORECASE | re.DOTALL,
        ):
            methods = re.findall(r'["\'](\w+)["\']', m.group(2) or "'GET'") or ["GET"]
            for method in methods:
                key = (method.upper(), m.group(1))
                if key not in seen:
                    seen.add(key)
                    routes.append(key)
    return routes


def _node_install(tree: dict) -> str:
    return "npm install --silent" if "package.json" in tree else ""


def _node_test(tree: dict) -> str:
    pkg = json.loads(tree.get("package.json", "{}"))
    return "npm test -- --forceExit" if "test" in pkg.get("scripts", {}) else ""


def _node_start(tree: dict) -> str:
    pkg = json.loads(tree.get("package.json", "{}"))
    if "start" in pkg.get("scripts", {}):
        return "npm start"
    if "index.js" in tree:
        return "node index.js"
    return ""


def _node_port(tree: dict) -> int:
    for c in tree.values():
        m = re.search(r"port[=\s:]+(\d{4,5})", c, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return 3000


def _node_routes(tree: dict) -> list[tuple]:
    """
    Supports both flat Express (app.get('/path')) and the router pattern
    (app.use('/prefix', require('./routes/name')) + router.get('/sub-path')).
    """
    routes: list[tuple] = []
    seen: set = set()
    prefix_map: dict[str, str] = {}

    # Step 1: build prefix map from app.use('/prefix', require('./routes/stem'))
    use_pat = re.compile(
        r"app\.use\s*\(\s*['\"]([^'\"]+)['\"]"
        r".*?require\s*\(['\"]\.?\.?/?(?:routes/)?(\w+)['\"]",
        re.IGNORECASE,
    )
    for content in tree.values():
        for m in use_pat.finditer(content):
            prefix_map[m.group(2).lower()] = m.group(1).rstrip("/")

    # Step 2: extract routes, applying prefix based on file stem
    route_pat = re.compile(
        r'(?:app|router)\.(get|post|put|patch|delete)\s*\(\s*["\']([^"\']+)["\']',
        re.IGNORECASE,
    )
    for filename, content in tree.items():
        stem = re.sub(r".+/", "", filename).replace(".js", "").lower()
        prefix = prefix_map.get(stem, "")
        for m in route_pat.finditer(content):
            method = m.group(1).upper()
            full = (prefix + "/" + m.group(2).lstrip("/")).rstrip("/") or "/"
            full = re.sub(r"/+", "/", full)
            if not full.startswith("/"):
                full = "/" + full
            key = (method, full)
            if key not in seen:
                seen.add(key)
                routes.append(key)

    return routes


# ---------------------------------------------------------------------------
# PROFILES
# ---------------------------------------------------------------------------

PROFILES: list[RuntimeProfile] = [
    RuntimeProfile(
        name="python",
        docker_image="python:3.12-slim",
        detect_files=["requirements.txt", "pyproject.toml", "*.py"],
        install_fn=_py_install,
        test_fn=_py_test,
        start_fn=_py_start,
        port_fn=_py_port,
        routes_fn=_py_routes,
    ),
    RuntimeProfile(
        name="node",
        docker_image="node:20-slim",
        detect_files=["package.json"],
        install_fn=_node_install,
        test_fn=_node_test,
        start_fn=_node_start,
        port_fn=_node_port,
        routes_fn=_node_routes,
    ),
]


def detect_profile(tree: dict[str, str]) -> RuntimeProfile:
    """Return the first PROFILES entry whose detection files match the tree."""
    for profile in PROFILES:
        for pattern in profile.detect_files:
            if pattern.startswith("*"):
                if any(f.endswith(pattern[1:]) for f in tree):
                    return profile
            elif pattern in tree:
                return profile
    return PROFILES[0]


class SmokeRoute(BaseModel):
    method: str
    path: str
    body: Optional[dict] = None


def _substitute_params(path: str) -> str:
    path = re.sub(r"\{[^}]+\}", "1", path)  # FastAPI {id}
    path = re.sub(r"<(?:[^:>]+:)?[^>]+>", "1", path)  # Flask <int:id>
    path = re.sub(r":\w+", "1", path)  # Express :id
    return path


def _build_smoke_routes(
    tree: dict[str, str], profile: RuntimeProfile, port: int
) -> list[SmokeRoute]:
    """Deterministic — reads actual registered routes, never involves LLM."""
    raw = profile.routes_fn(tree)
    meaningful = [(m, p) for m, p in raw if not (m == "GET" and p == "/")]
    pairs = meaningful if meaningful else raw
    routes = []
    for method, path in pairs:
        clean = _substitute_params(path)
        body = (
            {"title": "smoke-test", "description": "sandbox test"}
            if method in ("POST", "PUT", "PATCH")
            else None
        )
        routes.append(SmokeRoute(method=method, path=clean, body=body))
    return routes


class ExecutionPlan(BaseModel):
    docker_image: str = Field(default=_DEFAULT_IMAGE)
    install_cmd: str = Field(default="")
    test_cmd: str = Field(default="")
    start_cmd: str = Field(default="")
    port: int = Field(default=8000)
    has_server: bool = Field(default=False)

    @field_validator("docker_image")
    @classmethod
    def _valid_image(cls, v: str) -> str:
        return v if v in APPROVED_IMAGES else _DEFAULT_IMAGE

    @field_validator("port")
    @classmethod
    def _valid_port(cls, v: int) -> int:
        return v if 1024 <= v <= 65535 else 8000


def _plan_from_profile(tree: dict[str, str], profile: RuntimeProfile) -> ExecutionPlan:
    """Deterministic plan built from RuntimeProfile — no LLM needed."""
    start = profile.start_fn(tree)
    return ExecutionPlan(
        docker_image=profile.docker_image,
        install_cmd=profile.install_fn(tree),
        test_cmd=profile.test_fn(tree),
        start_cmd=start,
        port=profile.port_fn(tree),
        has_server=bool(start),
    )


# ---------------------------------------------------------------------------
# SandboxPlanner — optional LLM override for edge cases
# ---------------------------------------------------------------------------


class SandboxPlanner:
    """
    Uses the LLM only as a fallback for projects whose layout doesn't match
    any RuntimeProfile (e.g. unusual monorepos, languages not yet in PROFILES).
    The profile-based plan is always computed first and used as the baseline.
    Route extraction is ALWAYS deterministic regardless of planner output.
    """

    def __init__(self, client):
        from agent_framework import Agent
        from utils import get_prompt

        self._agent = Agent(
            name="SandboxPlannerAgent",
            instructions=get_prompt("sandbox-planner-agent-instructions"),
            client=client,
        )

    async def plan(
        self, tree: dict[str, str], profile: RuntimeProfile
    ) -> tuple[ExecutionPlan, list[SmokeRoute]]:
        from utils import format_codebase, log

        base_plan = _plan_from_profile(tree, profile)

        # Only call the LLM if the profile-based plan has no start command
        # and no test command — i.e. the profile couldn't figure it out.
        final_plan = base_plan
        if not base_plan.start_cmd and not base_plan.test_cmd:
            try:
                response = await asyncio.wait_for(
                    self._agent.run(
                        f"Produce an ExecutionPlan for this code:\n\n{format_codebase(tree)}",
                        options={"response_format": ExecutionPlan},
                    ),
                    timeout=TIMEOUT_PLAN,
                )
                if response.value:
                    final_plan = response.value
                    log.info("SandboxPlanner: using LLM override plan.")
            except Exception as e:
                log.warning(
                    f"SandboxPlanner LLM call failed ({e}), using profile plan."
                )

        routes = (
            _build_smoke_routes(tree, profile, final_plan.port)
            if final_plan.has_server
            else []
        )

        log.info(
            f"Sandbox plan: image={final_plan.docker_image} "
            f"has_server={final_plan.has_server} "
            f"routes={len(routes)}"
        )
        return final_plan, routes


# ---------------------------------------------------------------------------
# Subprocess helper
# ---------------------------------------------------------------------------


async def _run(
    *args: str,
    cwd: Path | None = None,
    timeout: int = 60,
) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd) if cwd else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        return -1, f"[TIMEOUT after {timeout}s]"
    return proc.returncode, stdout.decode(errors="replace")


async def _docker_available() -> bool:
    code, _ = await _run("docker", "info", timeout=10)
    return code == 0


class DockerSandbox:
    """
    Executes a code snapshot in an isolated Docker container.

    Usage:
        sandbox = DockerSandbox(planner)
        result = await sandbox.run(tree, acceptance_criteria)
    """

    def __init__(self, planner: SandboxPlanner):
        self._planner = planner

    async def run(
        self,
        tree: dict[str, str],
        acceptance_criteria: list[str],
    ) -> ExecutionResult:
        profile = detect_profile(tree)
        plan, routes = await self._planner.plan(tree, profile)

        if not await _docker_available():
            return ExecutionResult(
                success=False,
                exit_code=1,
                test_output="(Docker unavailable)",
                smoke_output="(Docker unavailable)",
            )
        return await self._run_docker(tree, plan, routes)

    async def _run_docker(
        self,
        tree: dict[str, str],
        plan: ExecutionPlan,
        routes: list[SmokeRoute],
    ) -> ExecutionResult:
        with tempfile.TemporaryDirectory() as tmpdir:
            workdir = Path(tmpdir) / "code"
            workdir.mkdir()
            _write_tree(tree, workdir)
            test_output = await self._phase_tests(workdir, plan)
            smoke_output = await self._phase_smoke(workdir, plan, routes)

        tests_ok = "failed" not in test_output.lower() and "[TIMEOUT" not in test_output
        smoke_ok = (
            "SMOKE FAIL" not in smoke_output
            and "[TIMEOUT" not in smoke_output
            and "SERVER_START_FAILED" not in smoke_output
        )
        ok = tests_ok and smoke_ok
        return ExecutionResult(
            success=ok,
            exit_code=0 if ok else 1,
            test_output=test_output,
            smoke_output=smoke_output,
        )

    async def _phase_tests(self, workdir: Path, plan: ExecutionPlan) -> str:
        if not plan.test_cmd:
            return "(no test suite detected)"
        full_cmd = (
            f"{plan.install_cmd} && {plan.test_cmd}"
            if plan.install_cmd
            else plan.test_cmd
        )
        code, output = await _run(
            "docker",
            "run",
            "--rm",
            "--workdir",
            "/app",
            "-v",
            f"{workdir}:/app",
            plan.docker_image,
            "sh",
            "-c",
            full_cmd,
            timeout=TIMEOUT_INSTALL + TIMEOUT_TESTS,
        )
        return output

    async def _phase_smoke(
        self, workdir: Path, plan: ExecutionPlan, routes: list[SmokeRoute]
    ) -> str:
        if not plan.has_server or not plan.start_cmd:
            return "(no server — smoke tests skipped)"
        if not routes:
            return "(no routes found in code — smoke tests skipped)"

        curl_calls = []
        for route in routes:
            url = f"http://localhost:{plan.port}{route.path}"
            curl = f'curl -s -o /dev/null -w "%{{http_code}} {route.method} {url}\\n" -X {route.method}'
            if route.body:
                curl += f" -H 'Content-Type: application/json' -d '{json.dumps(route.body)}'"
            curl += f" {url}"
            curl_calls.append(curl)

        script = f"""
apt-get update -qq && apt-get install -y -qq curl > /dev/null 2>&1
{plan.install_cmd or "true"} > /dev/null 2>&1
{plan.start_cmd} &
SERVER_PID=$!
READY=0
for i in $(seq 1 {TIMEOUT_START}); do
  curl -s http://localhost:{plan.port}/ > /dev/null 2>&1 && READY=1 && break
  sleep 1
done
if [ $READY -eq 0 ]; then
  echo "SERVER_START_FAILED: server did not respond within {TIMEOUT_START}s"
  kill $SERVER_PID 2>/dev/null || true
  exit 1
fi
echo "--- Smoke test results ---"
{chr(10).join(curl_calls)}
kill $SERVER_PID 2>/dev/null || true
""".strip()

        _, output = await _run(
            "docker",
            "run",
            "--rm",
            "--workdir",
            "/app",
            "-v",
            f"{workdir}:/app",
            plan.docker_image,
            "sh",
            "-c",
            script,
            timeout=TIMEOUT_INSTALL + TIMEOUT_START + len(routes) * TIMEOUT_SMOKE,
        )
        annotated = []
        for line in output.splitlines():
            m = re.match(r"^(\d{3}) (GET|POST|PUT|PATCH|DELETE) (.+)$", line)
            if m:
                status = int(m.group(1))
                tag = "SMOKE PASS" if 200 <= status < 300 else "SMOKE FAIL"
                annotated.append(f"{tag} [{status}] {m.group(2)} {m.group(3)}")
            else:
                annotated.append(line)
        return "\n".join(annotated)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _write_tree(tree: dict[str, str], target: Path) -> None:
    for rel_path, content in tree.items():
        file_path = target / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")
