import asyncio
import json
import re
import tempfile
from pathlib import Path

from models import ExecutionResult
from sandbox.models import ExecutionPlan, SmokeRoute
from sandbox.profiles import detect_profile

TIMEOUT_INSTALL = 120
TIMEOUT_TESTS = 60
TIMEOUT_START = 15
TIMEOUT_SMOKE = 10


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
    return proc.returncode or 0, stdout.decode(errors="replace")


async def _docker_available() -> bool:
    code, _ = await _run("docker", "info", timeout=10)
    return code == 0


def _write_tree(tree: dict[str, str], target: Path) -> None:
    for rel_path, content in tree.items():
        file_path = target / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")


class DockerSandbox:
    """
    Executes a code snapshot in an isolated Docker container.

    Usage:
        sandbox = DockerSandbox(planner)
        result = await sandbox.run(tree, acceptance_criteria)
    """

    def __init__(self, planner):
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
        full_cmd = f"{plan.install_cmd} && {plan.test_cmd}" if plan.install_cmd else plan.test_cmd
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

    async def _phase_smoke(self, workdir: Path, plan: ExecutionPlan, routes: list[SmokeRoute]) -> str:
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
