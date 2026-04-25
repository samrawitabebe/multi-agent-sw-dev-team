import json
import re
from dataclasses import dataclass
from typing import Callable

from sandbox.models import ExecutionPlan, SmokeRoute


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
    routes_fn: Callable[[dict], list[tuple]]


# ---------------------------------------------------------------------------
# Python profile helpers
# ---------------------------------------------------------------------------


def _py_install(tree: dict) -> str:
    if "requirements.txt" in tree:
        return "pip install -r requirements.txt -q"
    if "pyproject.toml" in tree:
        return "pip install -e . -q"
    return ""


def _py_test(tree: dict) -> str:
    has = any(f.startswith("test") or "/test" in f or f.endswith("_test.py") for f in tree)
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
        for m in re.finditer(
            r'@(?:app|router)\.(get|post|put|patch|delete)\s*\(\s*["\']([^"\']+)["\']',
            content,
            re.IGNORECASE,
        ):
            key = (m.group(1).upper(), m.group(2))
            if key not in seen:
                seen.add(key)
                routes.append(key)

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


# ---------------------------------------------------------------------------
# Node profile helpers
# ---------------------------------------------------------------------------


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
    routes: list[tuple] = []
    seen: set = set()
    prefix_map: dict[str, str] = {}

    use_pat = re.compile(
        r"app\.use\s*\(\s*['\"]([^'\"]+)['\"]"
        r".*?require\s*\(['\"]\.?\.?/?(?:routes/)?(\w+)['\"]",
        re.IGNORECASE,
    )
    for content in tree.values():
        for m in use_pat.finditer(content):
            prefix_map[m.group(2).lower()] = m.group(1).rstrip("/")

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


# ---------------------------------------------------------------------------
# Smoke route builder — deterministic, no LLM
# ---------------------------------------------------------------------------


def _substitute_params(path: str) -> str:
    path = re.sub(r"\{[^}]+\}", "1", path)
    path = re.sub(r"<(?:[^:>]+:)?[^>]+>", "1", path)
    path = re.sub(r":\w+", "1", path)
    return path


def build_smoke_routes(tree: dict[str, str], profile: RuntimeProfile, port: int) -> list[SmokeRoute]:
    """Deterministic — reads actual registered routes, never involves LLM."""
    raw = profile.routes_fn(tree)
    meaningful = [(m, p) for m, p in raw if not (m == "GET" and p == "/")]
    pairs = meaningful if meaningful else raw
    routes = []
    for method, path in pairs:
        clean = _substitute_params(path)
        body = {"title": "smoke-test", "description": "sandbox test"} if method in ("POST", "PUT", "PATCH") else None
        routes.append(SmokeRoute(method=method, path=clean, body=body))
    return routes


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
