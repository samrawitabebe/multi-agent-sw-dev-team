"""Runtime profiles: stack-specific (Python, Node, …) but framework-agnostic
within each stack.

The sandbox layer detects the project's stack from its file tree and uses a
RuntimeProfile to install dependencies, run the project's own test suite, and
start the project's HTTP server.
"""

import json
import re
from dataclasses import dataclass
from typing import Callable

from sandbox.models import ExecutionPlan
from utils.logging import log


def _safe_load_package_json(tree: dict) -> dict:
    """
    Parse package.json from the tree, returning {} on any failure.
    """
    raw = tree.get("package.json", "")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as e:
        log.warning(f"Sandbox: malformed package.json — treating as empty ({e})")
        return {}
    return parsed if isinstance(parsed, dict) else {}


@dataclass
class RuntimeProfile:
    """Encapsulates everything the sandbox needs to know about a language/runtime."""

    name: str
    docker_image: str
    detect_files: list[str]
    install_fn: Callable[[dict], str]
    test_fn: Callable[[dict], str]
    start_fn: Callable[[dict], str]
    port_fn: Callable[[dict], int]


# ---------------------------------------------------------------------------
# Python profile helpers
# ---------------------------------------------------------------------------


def _py_test_files(tree: dict) -> dict[str, str]:
    return {f: c for f, c in tree.items() if f.startswith("test") or "/test" in f or f.endswith("_test.py")}


def _py_test_extras(tree: dict) -> list[str]:
    blob = "\n".join(_py_test_files(tree).values())
    extras: list[str] = []
    if "@pytest.mark.asyncio" in blob or "pytest_asyncio" in blob:
        extras.append("pytest-asyncio")
    if "httpx.AsyncClient" in blob or "from httpx" in blob or "import httpx" in blob:
        extras.append("httpx")
    if "TestClient" in blob and "fastapi" in blob.lower():
        extras.append("httpx")
    return list(dict.fromkeys(extras))


def _py_install(tree: dict) -> str:
    cmds: list[str] = []
    if "requirements.txt" in tree:
        cmds.append("pip install -r requirements.txt -q")
    if "pyproject.toml" in tree:
        cmds.append("pip install -e . -q")
    extras = _py_test_extras(tree)
    if extras:
        cmds.append(f"pip install {' '.join(extras)} -q")
    return " && ".join(cmds)


def _py_test(tree: dict) -> str:
    if not _py_test_files(tree):
        return ""
    return "PYTHONPATH=/app pytest -v --tb=short --no-header"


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


# ---------------------------------------------------------------------------
# Node profile helpers
# ---------------------------------------------------------------------------


def _node_install(tree: dict) -> str:
    return "npm install --silent" if "package.json" in tree else ""


def _node_test(tree: dict) -> str:
    pkg = _safe_load_package_json(tree)
    return "npm test -- --forceExit" if "test" in pkg.get("scripts", {}) else ""


def _node_start(tree: dict) -> str:
    pkg = _safe_load_package_json(tree)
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


# ---------------------------------------------------------------------------
# PROFILES registry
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
    ),
    RuntimeProfile(
        name="node",
        docker_image="node:20-slim",
        detect_files=["package.json"],
        install_fn=_node_install,
        test_fn=_node_test,
        start_fn=_node_start,
        port_fn=_node_port,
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


def plan_from_profile(tree: dict[str, str], profile: RuntimeProfile) -> ExecutionPlan:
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
