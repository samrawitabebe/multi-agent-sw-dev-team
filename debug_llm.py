import requests

from config import API_KEY, BASE_URL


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


import asyncio
import json
from config import repo
from agents.orchestration import Developer
from models import UserStory, CodeIncrement

from agents.developer import Developer
from agent_framework.openai import OpenAIChatClient


async def debug_developer_isolation():
    print("=== [DEBUG] Starting Developer Isolation Test ===")

    # Use 'mini' instead of 'coder' to verify if the endpoint/model is the issue
    # Strictly using only model_id, api_key, and base_url
    client = OpenAIChatClient(model_id="mini", api_key=API_KEY, base_url=BASE_URL)

    dev = Developer(client=client)

    mock_story = UserStory(
        title="Ping Route",
        description="Create a FastAPI GET /ping route that returns {'status': 'ok'}",
        acceptance_criteria=["Return 200 OK", "JSON body matches spec"],
    )

    print("\n[1/3] Reading Repository...")
    current_codebase = repo.read_main_tree()

    print("\n[2/3] Sending Request to Model (mini)...")

    prompt = (
        f"Existing Codebase: {current_codebase}\n"
        f"Task: {mock_story.title}\n"
        f"Description: {mock_story.description}"
    )

    start_time = asyncio.get_event_loop().time()

    try:
        # We still use the 'options' in the run() call because that
        # is handled by the Agent/Telemetry layer, not the Client constructor.
        response = await asyncio.wait_for(
            dev.agent.run(prompt, options={"response_format": CodeIncrement}),
            timeout=60.0,
        )

        end_time = asyncio.get_event_loop().time()
        print(f"\n[3/3] Response Received! (Took {end_time - start_time:.2f}s)")

        if response.value:
            print("\n--- [SUCCESS] ---")
            print(json.dumps(response.value.model_dump(), indent=2))
        else:
            print("\n--- [FAILED] ---")
            print(response.text)

    except asyncio.TimeoutError:
        print("\n[TIMEOUT]: 'mini' also failed. This suggests a network/gateway issue.")
    except Exception as e:
        print(f"\n[EXCEPTION]: {e}")


if __name__ == "__main__":
    models = check_einfra_connectivity()
    print("\nFirst model:", models[0] if models else "NONE")
    asyncio.run(debug_developer_isolation())
