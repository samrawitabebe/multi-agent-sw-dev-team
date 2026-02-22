from pathlib import Path
from agent_framework.openai import OpenAIChatClient

import os
from dotenv import load_dotenv

from repository import Repository

load_dotenv()

API_KEY = os.getenv("OPENAI_API_KEY")
BASE_URL = os.getenv("OPENAI_BASE_URL")
MODEL_NAME = os.getenv("OPENAI_MODEL_NAME")

if not all([API_KEY, BASE_URL, MODEL_NAME]):
    raise ValueError(
        "Missing variables in .env file. Ensure OPENAI_API_KEY, OPENAI_BASE_URL, and OPENAI_MODEL_NAME are set."
    )

BASE_DIR = Path(__file__).parent
repo = Repository(str(BASE_DIR / "repo"))
repo.init_repo()


def get_client() -> OpenAIChatClient:
    """Returns the configured OpenAI client."""
    return OpenAIChatClient(model_id=MODEL_NAME, api_key=API_KEY, base_url=BASE_URL)
