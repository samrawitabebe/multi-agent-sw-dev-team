import asyncio
import tempfile
from pathlib import Path

from models import ExecutionResult
from sandbox.models import ExecutionPlan
from sandbox.profiles import detect_profile

TIMEOUT_INSTALL = 120
TIMEOUT_TESTS = 60
TIMEOUT_START = 15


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

    Two-phase verification:
      1. Tests phase — runs the project's own test suite (whatever the
         RuntimeProfile resolves: `pytest`, `npm test`, etc). The exit
         code of the test command is the authoritative signal for
         test correctness, including route correctness.
      2. Smoke phase — only runs if the project starts an HTTP server.
         Verifies that the server actually boots and accepts TCP
         connections.
    """

    def __init__(self, planner):
        self._planner = planner

    async def run(
        self,
        tree: dict[str, str],
        acceptance_criteria: list[str],
    ) -> ExecutionResult:
        profile = detect_profile(tree)
        plan = await self._planner.plan(tree, profile)

        if not await _docker_available():
            return ExecutionResult(
                success=False,
                exit_code=1,
                test_output="(Docker unavailable)",
                smoke_output="(Docker unavailable)",
            )
        return await self._run_docker(tree, plan)

    async def _run_docker(
        self,
        tree: dict[str, str],
        plan: ExecutionPlan,
    ) -> ExecutionResult:
        with tempfile.TemporaryDirectory() as tmpdir:
            workdir = Path(tmpdir) / "code"
            workdir.mkdir()
            _write_tree(tree, workdir)
            tests_exit_code, test_output = await self._phase_tests(workdir, plan)
            smoke_output = await self._phase_smoke(workdir, plan)

        # Use the actual container exit code as the authoritative test result
        # rather than text-matching the output. Sentinel values: -1 from
        # _run on timeout, 0 when no tests configured.
        if not plan.test_cmd:
            tests_ok = True  # no test suite is not a failure on its own
        elif tests_exit_code == -1:
            tests_ok = False  # _run timeout
        else:
            tests_ok = tests_exit_code == 0

        smoke_ok = "SERVER_START_FAILED" not in smoke_output and "[TIMEOUT" not in smoke_output
        ok = tests_ok and smoke_ok
        return ExecutionResult(
            success=ok,
            exit_code=0 if ok else 1,
            test_output=test_output,
            smoke_output=smoke_output,
        )

    async def _phase_tests(self, workdir: Path, plan: ExecutionPlan) -> tuple[int, str]:
        if not plan.test_cmd:
            return 0, "(no test suite detected)"
        full_cmd = f"{plan.install_cmd} && {plan.test_cmd}" if plan.install_cmd else plan.test_cmd
        return await _run(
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

    async def _phase_smoke(self, workdir: Path, plan: ExecutionPlan) -> str:
        if not plan.has_server or not plan.start_cmd:
            return "(no server — smoke skipped)"

        # Probe the listening port at the TCP layer instead of curling a
        # specific HTTP path. APIs that don't register a root route would
        # 404 on a GET / probe even though the server is fully up.
        # Python is used because it ships with every approved image and
        # avoids an apt-get round-trip.
        tcp_probe = (
            'python -c "import socket,sys; s=socket.socket(); s.settimeout(1); '
            f"sys.exit(0 if s.connect_ex(('127.0.0.1', {plan.port})) == 0 else 1)"
            '"'
        )
        script = f"""
{plan.install_cmd or "true"} > /dev/null 2>&1
{plan.start_cmd} &
SERVER_PID=$!
READY=0
for i in $(seq 1 {TIMEOUT_START}); do
  {tcp_probe} && READY=1 && break
  sleep 1
done
if [ $READY -eq 0 ]; then
  echo "SERVER_START_FAILED: server did not accept TCP on port {plan.port} within {TIMEOUT_START}s"
  kill $SERVER_PID 2>/dev/null || true
  exit 1
fi
echo "SMOKE PASS: server accepted TCP on port {plan.port}"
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
            timeout=TIMEOUT_INSTALL + TIMEOUT_START + 10,
        )
        return output
