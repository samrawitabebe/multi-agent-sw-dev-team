import os
from pathlib import Path

from agent_framework.openai import OpenAIChatCompletionClient
from dotenv import load_dotenv

from repos.local import Repository

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL")
OPENAI_MODEL_NAME = os.getenv("OPENAI_MODEL_NAME")
MEM0_API_KEY = os.getenv("MEM0_API_KEY")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_OWNER = os.getenv("GITHUB_OWNER")
SDLC_MODE = os.getenv("SDLC_MODE", "local")
LANGFUSE_HOST = os.getenv("LANGFUSE_HOST")
LANGFUSE_PROJECT_ID = os.getenv("LANGFUSE_PROJECT_ID")

if not all([OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL_NAME]):
    raise ValueError(
        "Missing variables in .env file. Ensure OPENAI_API_KEY, OPENAI_BASE_URL, and OPENAI_MODEL_NAME are set."
    )

BASE_DIR = Path(__file__).parent
PROJECT_ROOT = BASE_DIR.parent
STANDARDS_DIR = Path(os.getenv("STANDARDS_DIR", str(BASE_DIR / "standards")))
DEFAULT_STANDARDS_FILE = "_default.md"
CHECKPOINT_DIR = Path(os.getenv("CHECKPOINT_DIR", str(PROJECT_ROOT / ".checkpoints")))
DEPLOY_DIR = Path(os.getenv("DEPLOY_DIR", str(PROJECT_ROOT / "deploy")))
REPO_DIR = Path(os.getenv("REPO_DIR", str(PROJECT_ROOT / "repo")))
repo = Repository(str(REPO_DIR))
repo.init_repo()

CODER_MODEL = os.getenv("CODER_MODEL", "coder")


def openai_client(model: str | None = None) -> OpenAIChatCompletionClient:
    return OpenAIChatCompletionClient(
        model=model or OPENAI_MODEL_NAME, api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL
    )
