"""
Standalone debug script — tests connectivity and the Developer agent in isolation.
Run directly: python debug_llm.py
"""

import asyncio
import json

import requests
from agent_framework.openai import OpenAIChatClient

from agents.developer import Developer
from config import OPENAI_API_KEY, OPENAI_BASE_URL, repo
from memory import ProjectMemory
from models import CodeIncrement, UserStory
from utils import log


def check_connectivity():
    try:
        response = requests.get(
            f"{OPENAI_BASE_URL}/models",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            timeout=10,
        )
    except requests.RequestException as e:
        log.error(f"Connectivity check failed: {e}")
        return []

    if response.status_code != 200:
        log.error(f"Connectivity check failed: {response.status_code} {response.text}")
        return []

    models = [m["id"] for m in response.json().get("data", [])]
    log.info(f"[E-INFRA] {len(models)} models available")
    for m in models:
        log.info(f"  - {m}")
    return models


def memory_client_test():
    from memory import ProjectMemory

    log.info("Testing ProjectMemory client...")
    memory = ProjectMemory(project_name="todo-api-fastapi")
    if memory._enabled and memory._client:
        log.info("ProjectMemory initialized successfully!")
        log.info("--- Testing search ---")
        test = memory.search_project_memory("tech stack and file structure")
        if test and "no relevant" not in test:
            log.info(f"Memory recall test:\n{test}")
        else:
            log.info("Memory recall test: no memories yet for this project")

        log.info("--- Testing store (write) ---")
        try:
            memory._client.add(
                [
                    {
                        "role": "user",
                        "content": "Test: project uses FastAPI on port 8000",
                    }
                ],
                user_id=memory._user_id,
                metadata={"story": "test", "revision_count": 0},
            )
            log.info("Store test: memory written successfully")

            result = memory.search_project_memory("FastAPI port")
            if result and "no relevant" not in result:
                log.info(f"Round-trip test passed:\n{result}")
            else:
                log.warning("Round-trip test: written memory not found — may take a moment to index")
        except Exception as e:
            log.error(f"Store test failed: {e}")
    else:
        log.warning("ProjectMemory is not enabled. Check configuration and dependencies.")


async def debug_developer_isolation():
    log.info("Developer Isolation Test")
    client = OpenAIChatClient(model="mini", api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)
    memory = ProjectMemory(project_name="debug-project")
    dev = Developer(client=client, memory=memory)

    mock_story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["Return 200 OK", "JSON body is {'status': 'ok'}"],
    )

    log.info("[1/3] Reading repository state...")
    codebase = repo.read_main_tree()
    log.info(f"  {len(codebase)} files in main")

    log.info("[2/3] Sending request to Developer agent...")
    start = asyncio.get_event_loop().time()

    # Build a minimal state for the standalone test
    from utils import format_codebase

    prompt = (
        f"Implement the following user story.\n\n"
        f"Title: {mock_story.title}\n"
        f"Description: {mock_story.description}\n"
        f"Acceptance Criteria:\n"
        + "\n".join(f"- {c}" for c in mock_story.acceptance_criteria)
        + f"\n\nExisting Codebase:\n{format_codebase(codebase)}"
    )

    try:
        response = await asyncio.wait_for(
            dev.agent.run(
                prompt,
                options={"response_format": {"type": "json_schema", "schema": CodeIncrement.model_json_schema()}},
            ),
            timeout=60.0,
        )
        elapsed = asyncio.get_event_loop().time() - start
        log.info(f"[3/3] Response received in {elapsed:.2f}s")

        if response.value:
            artifact: CodeIncrement = (
                CodeIncrement(**response.value) if isinstance(response.value, dict) else response.value
            )
            log.info("SUCCESS: valid CodeIncrement received")
            log.info(
                f"  +{len(artifact.patch.added)} added, ~{len(artifact.patch.modified)} modified, -{len(artifact.patch.deleted)} deleted"
            )
            log.info(json.dumps(artifact.model_dump(), indent=2))
        else:
            log.error("FAILED: no CodeIncrement in response")
            log.error(response.text)

    except asyncio.TimeoutError:
        log.error("TIMEOUT: model took >60s")
    except Exception as e:
        log.error(f"Exception: {e}")


if __name__ == "__main__":
    models = check_connectivity()
    memory_client_test()
    if models:
        asyncio.run(debug_developer_isolation())
    else:
        log.error("Skipping developer test — no models reachable.")
