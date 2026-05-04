import pytest

from sandbox.models import ExecutionPlan
from sandbox.profiles import PROFILES, detect_profile, plan_from_profile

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
    assert "PYTHONPATH=/app" in plan.test_cmd
    assert plan.has_server is False


@pytest.mark.unit
def test_python_plan_no_server_no_tests():
    tree = {"requirements.txt": "requests", "utils.py": "def helper(): pass"}
    plan = plan_from_profile(tree, _PYTHON)
    assert plan.has_server is False
    assert plan.test_cmd == ""


# ---------------------------------------------------------------------------
# Python install — auto-detected test extras
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_python_install_adds_pytest_asyncio_when_marker_present():
    tree = {
        "requirements.txt": "fastapi",
        "tests/test_x.py": "import pytest\n@pytest.mark.asyncio\nasync def test_x(): pass",
    }
    plan = plan_from_profile(tree, _PYTHON)
    assert "pip install pytest-asyncio" in plan.install_cmd


@pytest.mark.unit
def test_python_install_adds_pytest_asyncio_when_module_imported():
    tree = {
        "requirements.txt": "fastapi",
        "tests/test_x.py": "import pytest_asyncio\n",
    }
    plan = plan_from_profile(tree, _PYTHON)
    assert "pip install pytest-asyncio" in plan.install_cmd


@pytest.mark.unit
def test_python_install_adds_httpx_for_async_client():
    tree = {
        "requirements.txt": "fastapi",
        "tests/test_x.py": "from httpx import AsyncClient\n",
    }
    plan = plan_from_profile(tree, _PYTHON)
    assert "httpx" in plan.install_cmd


@pytest.mark.unit
def test_python_install_adds_httpx_for_fastapi_testclient():
    tree = {
        "requirements.txt": "fastapi",
        "tests/test_x.py": "from fastapi.testclient import TestClient\n",
    }
    plan = plan_from_profile(tree, _PYTHON)
    assert "httpx" in plan.install_cmd


@pytest.mark.unit
def test_python_install_extras_dedup():
    tree = {
        "requirements.txt": "fastapi",
        "tests/test_x.py": (
            "import pytest\nimport httpx\nfrom httpx import AsyncClient\n"
            "@pytest.mark.asyncio\nasync def test_x(): pass\n"
        ),
    }
    plan = plan_from_profile(tree, _PYTHON)
    # httpx should appear at most once in the install command
    assert plan.install_cmd.count("httpx") == 1


@pytest.mark.unit
def test_python_install_no_extras_for_plain_tests():
    tree = {"requirements.txt": "fastapi", "tests/test_x.py": "def test_x(): assert 1 == 1"}
    plan = plan_from_profile(tree, _PYTHON)
    assert "pytest-asyncio" not in plan.install_cmd
    assert "httpx" not in plan.install_cmd


@pytest.mark.unit
def test_python_install_extras_inspect_only_test_files():
    tree = {
        "requirements.txt": "fastapi",
        "src/main.py": "@pytest.mark.asyncio\nasync def handler(): pass",
        "tests/test_x.py": "def test_x(): pass",
    }
    plan = plan_from_profile(tree, _PYTHON)
    assert "pytest-asyncio" not in plan.install_cmd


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


@pytest.mark.unit
def test_node_plan_handles_malformed_package_json():
    """Malformed package.json must not crash test/start command resolution."""
    plan = plan_from_profile({"package.json": "{not valid json"}, _NODE)
    # No usable scripts, no index.js fallback → both empty, no crash.
    assert plan.test_cmd == ""
    assert plan.start_cmd == ""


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
