import pytest

from sandbox.models import ExecutionPlan
from sandbox.profiles import (
    PROFILES,
    _substitute_params,
    build_smoke_routes,
    detect_profile,
    plan_from_profile,
)

_PYTHON = next(p for p in PROFILES if p.name == "python")
_NODE = next(p for p in PROFILES if p.name == "node")


# ---------------------------------------------------------------------------
# detect_profile
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_detect_python_by_requirements_txt():
    assert detect_profile({"requirements.txt": "fastapi"}).name == "python"


@pytest.mark.unit
def test_detect_python_by_pyproject_toml():
    assert detect_profile({"pyproject.toml": "[tool.poetry]"}).name == "python"


@pytest.mark.unit
def test_detect_python_by_file_extension():
    assert detect_profile({"app/main.py": "print('hi')"}).name == "python"


@pytest.mark.unit
def test_detect_node_by_package_json():
    tree = {"package.json": '{"name":"app"}', "index.js": "const x = 1"}
    assert detect_profile(tree).name == "node"


@pytest.mark.unit
def test_detect_fallback_to_python_on_empty():
    assert detect_profile({}).name == "python"


# ---------------------------------------------------------------------------
# plan_from_profile — Python
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_python_plan_fastapi_server():
    tree = {
        "requirements.txt": "fastapi\nuvicorn",
        "main.py": "from fastapi import FastAPI\napp = FastAPI()",
    }
    plan = plan_from_profile(tree, _PYTHON)
    assert plan.install_cmd == "pip install -r requirements.txt -q"
    assert "uvicorn" in plan.start_cmd
    assert plan.has_server is True


@pytest.mark.unit
def test_python_plan_flask_server():
    tree = {
        "requirements.txt": "flask",
        "app.py": "from flask import Flask\napp = Flask(__name__)",
    }
    plan = plan_from_profile(tree, _PYTHON)
    assert "python" in plan.start_cmd
    assert plan.has_server is True


@pytest.mark.unit
def test_python_plan_with_tests():
    tree = {"requirements.txt": "pytest", "test_app.py": "def test_ok(): pass"}
    plan = plan_from_profile(tree, _PYTHON)
    assert "pytest" in plan.test_cmd
    assert plan.has_server is False


@pytest.mark.unit
def test_python_plan_no_server_no_tests():
    tree = {"requirements.txt": "requests", "utils.py": "def helper(): pass"}
    plan = plan_from_profile(tree, _PYTHON)
    assert plan.has_server is False
    assert plan.test_cmd == ""


# ---------------------------------------------------------------------------
# plan_from_profile — Node
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_node_plan_with_start_script():
    pkg = '{"scripts": {"start": "node index.js", "test": "jest"}}'
    plan = plan_from_profile({"package.json": pkg}, _NODE)
    assert plan.install_cmd == "npm install --silent"
    assert plan.start_cmd == "npm start"
    assert plan.has_server is True


@pytest.mark.unit
def test_node_plan_with_index_js_fallback():
    plan = plan_from_profile({"package.json": "{}", "index.js": "const x = 1"}, _NODE)
    assert "node index.js" in plan.start_cmd


@pytest.mark.unit
def test_node_plan_with_test_script():
    pkg = '{"scripts": {"test": "jest"}}'
    plan = plan_from_profile({"package.json": pkg}, _NODE)
    assert "npm test" in plan.test_cmd


# ---------------------------------------------------------------------------
# Route extraction — Python (FastAPI / Flask)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_py_routes_fastapi():
    tree = {
        "main.py": """
from fastapi import FastAPI
app = FastAPI()

@app.get("/items")
def get_items(): pass

@app.post("/items")
def create_item(): pass

@app.delete("/items/{item_id}")
def delete_item(): pass
"""
    }
    routes = _PYTHON.routes_fn(tree)
    assert ("GET", "/items") in routes
    assert ("POST", "/items") in routes
    assert ("DELETE", "/items/{item_id}") in routes


@pytest.mark.unit
def test_py_routes_flask():
    tree = {
        "app.py": """
from flask import Flask
app = Flask(__name__)

@app.route("/users", methods=["GET", "POST"])
def users(): pass
"""
    }
    routes = _PYTHON.routes_fn(tree)
    assert ("GET", "/users") in routes
    assert ("POST", "/users") in routes


@pytest.mark.unit
def test_py_routes_empty_tree():
    assert _PYTHON.routes_fn({}) == []


# ---------------------------------------------------------------------------
# Route extraction — Node (Express)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_node_routes_flat_express():
    tree = {
        "index.js": """
const app = require('express')();
app.get('/users', (req, res) => res.json([]));
app.post('/users', (req, res) => res.json({}));
"""
    }
    routes = _NODE.routes_fn(tree)
    assert ("GET", "/users") in routes
    assert ("POST", "/users") in routes


@pytest.mark.unit
def test_node_routes_empty_tree():
    assert _NODE.routes_fn({}) == []


# ---------------------------------------------------------------------------
# _substitute_params
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_substitute_curly_brace_param():
    assert _substitute_params("/items/{item_id}") == "/items/1"


@pytest.mark.unit
def test_substitute_flask_param():
    assert _substitute_params("/users/<int:user_id>") == "/users/1"


@pytest.mark.unit
def test_substitute_express_param():
    assert _substitute_params("/posts/:id/comments/:cid") == "/posts/1/comments/1"


@pytest.mark.unit
def test_substitute_no_params():
    assert _substitute_params("/health") == "/health"


@pytest.mark.unit
def test_substitute_multiple_curly():
    assert _substitute_params("/a/{x}/b/{y}") == "/a/1/b/1"


# ---------------------------------------------------------------------------
# build_smoke_routes
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_smoke_routes_post_gets_body():
    tree = {
        "main.py": """
from fastapi import FastAPI
app = FastAPI()

@app.post("/todos")
def create_todo(): pass
"""
    }
    routes = build_smoke_routes(tree, _PYTHON, port=8000)
    post_routes = [r for r in routes if r.method == "POST"]
    assert len(post_routes) == 1
    assert post_routes[0].body is not None


@pytest.mark.unit
def test_smoke_routes_get_has_no_body():
    tree = {
        "main.py": """
from fastapi import FastAPI
app = FastAPI()

@app.get("/todos")
def list_todos(): pass
"""
    }
    routes = build_smoke_routes(tree, _PYTHON, port=8000)
    get_routes = [r for r in routes if r.method == "GET"]
    assert all(r.body is None for r in get_routes)


@pytest.mark.unit
def test_smoke_routes_substitutes_path_params():
    tree = {
        "main.py": """
from fastapi import FastAPI
app = FastAPI()

@app.get("/items/{item_id}")
def get_item(): pass
"""
    }
    routes = build_smoke_routes(tree, _PYTHON, port=8000)
    assert all("{" not in r.path for r in routes)


@pytest.mark.unit
def test_smoke_routes_empty_tree():
    routes = build_smoke_routes({}, _PYTHON, port=8000)
    assert routes == []


# ---------------------------------------------------------------------------
# ExecutionPlan validators
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_execution_plan_rejects_unapproved_image():
    plan = ExecutionPlan(docker_image="malicious/image:latest")
    assert plan.docker_image == "python:3.12-slim"


@pytest.mark.unit
def test_execution_plan_accepts_approved_image():
    plan = ExecutionPlan(docker_image="node:20-slim")
    assert plan.docker_image == "node:20-slim"


@pytest.mark.unit
def test_execution_plan_rejects_privileged_port():
    plan = ExecutionPlan(port=80)
    assert plan.port == 8000


@pytest.mark.unit
def test_execution_plan_rejects_port_zero():
    plan = ExecutionPlan(port=0)
    assert plan.port == 8000


@pytest.mark.unit
def test_execution_plan_accepts_valid_port():
    plan = ExecutionPlan(port=3000)
    assert plan.port == 3000
