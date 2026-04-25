import pytest

from agents.sandbox_planner import SandboxPlanner
from config import openai_client
from sandbox.profiles import detect_profile


@pytest.mark.llm
@pytest.mark.asyncio
async def test_sandbox_planner_uses_profile_plan_for_fastapi_tree():
    client = openai_client()
    planner = SandboxPlanner(client=client)
    tree = {
        "main.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/ping')\ndef ping():\n    return {'status': 'ok'}\n"
    }
    profile = detect_profile(tree)

    plan, routes = await planner.plan(tree, profile)

    assert plan.has_server, "SandboxPlanner should detect a server when FastAPI is present."
    assert "uvicorn" in plan.start_cmd
    assert any(route.method == "GET" and route.path == "/ping" for route in routes)
