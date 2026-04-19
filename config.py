import os
from pathlib import Path

from agent_framework.openai import OpenAIChatCompletionClient
from dotenv import load_dotenv

from repository import Repository

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL")
OPENAI_MODEL_NAME = os.getenv("OPENAI_MODEL_NAME")
MEM0_API_KEY = os.getenv("MEM0_API_KEY")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_OWNER = os.getenv("GITHUB_OWNER")
SDLC_MODE = os.getenv("SDLC_MODE", "local")

if not all([OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL_NAME]):
    raise ValueError(
        "Missing variables in .env file. Ensure OPENAI_API_KEY, OPENAI_BASE_URL, and OPENAI_MODEL_NAME are set."
    )

BASE_DIR = Path(__file__).parent
STANDARDS_PATH = Path(os.getenv("STANDARDS_PATH", str(BASE_DIR / "standards.md")))
CHECKPOINT_DIR = Path(os.getenv("CHECKPOINT_DIR", str(BASE_DIR / ".checkpoints")))
repo = Repository(str(BASE_DIR / "repo"))
repo.init_repo()


def openai_chat_client() -> OpenAIChatCompletionClient:
    return OpenAIChatCompletionClient(model=OPENAI_MODEL_NAME, api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)


def openai_coder_client() -> OpenAIChatCompletionClient:
    return OpenAIChatCompletionClient(model=OPENAI_MODEL_NAME, api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)
