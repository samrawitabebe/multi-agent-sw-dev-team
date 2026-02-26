import requests

from config import API_KEY, BASE_URL
import asyncio
import json
from config import repo
from models import UserStory, CodeIncrement

from agents.developer import Developer
from agent_framework.openai import OpenAIChatClient
from utils import log


def check_einfra_connectivity():
    response = requests.get(
        f"{BASE_URL}/models", headers={"Authorization": f"Bearer {API_KEY}"}
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Connectivity check failed: {response.status_code} {response.text}"
        )

    data = response.json()
    models = [m["id"] for m in data.get("data", [])]

    print(f"[E-INFRA]: {len(models)} models available")
    for m in models[:10]:
        print("  -", m)

    return models


async def debug_developer_isolation():
    log.debug("Starting Developer Isolation Test")
    client = OpenAIChatClient(model_id="mini", api_key=API_KEY, base_url=BASE_URL)

    dev = Developer(client=client)

    mock_story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["Return 200 OK", "JSON body matches spec"],
    )

    log.debug("[1/3] Reading Repository...")
    current_codebase = repo.read_main_tree()

    log.debug("[2/3] Sending Request to Model (mini)...")

    prompt = (
        f"Existing Codebase: {current_codebase}"
        f"Task: {mock_story.title}"
        f"Description: {mock_story.description}"
    )

    start_time = asyncio.get_event_loop().time()

    try:
        response = await asyncio.wait_for(
            dev.agent.run(prompt, options={"response_format": CodeIncrement}),
            timeout=60.0,
        )

        end_time = asyncio.get_event_loop().time()
        log.debug(f"[3/3] Response Received! (Took {end_time - start_time:.2f}s)")

        if response.value:
            log.debug("SUCCESS: Model responded with a valid CodeIncrement object.")
            log.debug(json.dumps(response.value.model_dump(), indent=2))
        else:
            log.debug("--- [FAILED] ---")
            log.debug(response.text)

    except asyncio.TimeoutError:
        log.error("Timeout 'mini' also failed. This suggests a network/gateway issue.")
    except Exception as e:
        log.error(f"Exception occurred during Developer isolation test: {e}")


if __name__ == "__main__":
    models = check_einfra_connectivity()
    log.info("First model:", models[0] if models else "NONE")
    asyncio.run(debug_developer_isolation())
