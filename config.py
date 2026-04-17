import os
from pathlib import Path

from agent_framework.observability import (
    configure_otel_providers,
    enable_instrumentation,
)
from agent_framework.openai import OpenAIChatClient
from dotenv import load_dotenv
from langfuse import get_client

from repository import Repository
from utils import log

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL")
OPENAI_MODEL_NAME = os.getenv("OPENAI_MODEL_NAME")
MEM0_API_KEY = os.getenv("MEM0_API_KEY")
MEMORY_TOOLS_ENABLED = os.getenv("MEMORY_TOOLS_ENABLED", "true").lower() not in (
    "0",
    "false",
    "no",
)

if not all([OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL_NAME]):
    raise ValueError(
        "Missing variables in .env file. Ensure OPENAI_API_KEY, OPENAI_BASE_URL, and OPENAI_MODEL_NAME are set."
    )

BASE_DIR = Path(__file__).parent
STANDARDS_PATH = Path(os.getenv("STANDARDS_PATH", str(BASE_DIR / "standards.md")))
CHECKPOINT_DIR = Path(os.getenv("CHECKPOINT_DIR", str(BASE_DIR / ".checkpoints")))
repo = Repository(str(BASE_DIR / "repo"))
repo.init_repo()


def openai_chat_client() -> OpenAIChatClient:
    """Returns the configured OpenAI client."""
    return OpenAIChatClient(model=OPENAI_MODEL_NAME, api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)


def openai_coder_client() -> OpenAIChatClient:
    return OpenAIChatClient(model=OPENAI_MODEL_NAME, api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)


langfuse_client = get_client()
if langfuse_client.auth_check():
    log.info("Langfuse client is authenticated and ready!")
else:
    log.error("Langfuse authentication failed. Please check your credentials and host.")


def setup_observability():
    configure_otel_providers()
    enable_instrumentation(enable_sensitive_data=True)
    log.info("Langfuse tracing enabled.")
