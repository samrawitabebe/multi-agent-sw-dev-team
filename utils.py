from typing import Any
from agent_framework import WorkflowContext
import logging
import sys

CURRENT_ARTIFACT: str = "current_artifact"
CURRENT_STORY: str = "current_story"
PENDING_STORIES: str = "pending_stories"


def get_current_artifact(ctx: WorkflowContext[Any]) -> dict:
    try:
        return ctx.get_state(CURRENT_ARTIFACT)
    except KeyError:
        return {}


def get_current_story(ctx: WorkflowContext[Any]) -> dict:
    try:
        return ctx.get_state(CURRENT_STORY)
    except KeyError:
        return {}


class CustomFormatter(logging.Formatter):
    """Adds colors and clean formatting for debugging."""

    grey = "\x1b[38;20m"
    yellow = "\x1b[33;20m"
    red = "\x1b[31;20m"
    reset = "\x1b[0m"
    format_str = "[%(asctime)s] [%(filename)s] %(levelname)s: %(message)s"

    FORMATS = {
        logging.DEBUG: grey + format_str + reset,
        logging.INFO: grey + format_str + reset,
        logging.WARNING: yellow + format_str + reset,
        logging.ERROR: red + format_str + reset,
    }

    def format(self, record):
        log_fmt = self.FORMATS.get(record.levelno)
        formatter = logging.Formatter(log_fmt, datefmt="%Y-%m-%d %H:%M:%S")
        return formatter.format(record)


def get_logger(name: str):
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.DEBUG)
        ch = logging.StreamHandler(sys.stdout)
        ch.setFormatter(CustomFormatter())
        logger.addHandler(ch)
    return logger


log = get_logger("SdlcMultiAgentLlm")


def get_prompt(name: str, version: int | None = None):
    """Fetches and caches the prompt from Langfuse."""
    try:
        from config import langfuse_client

        prompt = langfuse_client.get_prompt(name, version=version)
        return prompt.prompt
    except Exception as e:
        log.error(f"Failed to fetch prompt '{name}' from Langfuse: {e}")
        return None
