import logging
import os
import re
import sys
from typing import Any

from agent_framework import WorkflowContext

from models import CodeIncrement, WorkflowState

WORKFLOW_STATE: str = "workflow_state"


def get_workflow_state(ctx: WorkflowContext[Any]) -> WorkflowState:
    try:
        raw_state = ctx.get_state(WORKFLOW_STATE)
        if not raw_state:
            return WorkflowState()
        return WorkflowState.model_validate(raw_state)
    except Exception:
        return WorkflowState()


def set_workflow_state(ctx: WorkflowContext[Any], state: WorkflowState) -> None:
    ctx.set_state(WORKFLOW_STATE, state.model_dump())


def format_codebase(tree: dict[str, str]) -> str:
    if not tree:
        return "(empty — no files yet)"
    parts = []
    for path, content in sorted(tree.items()):
        parts.append(f"### {path}\n```\n{content}\n```")
    return "\n\n".join(parts)


def build_patch_context(artifact: CodeIncrement) -> str:
    if not artifact:
        return "No code available"
    patch = artifact.patch
    parts = []
    for k, v in patch.added.items():
        parts.append(f"### ADDED: {k}\n```\n{v}\n```")
    for k, v in patch.modified.items():
        parts.append(f"### MODIFIED: {k}\n```\n{v}\n```")
    for k in patch.deleted:
        parts.append(f"### DELETED: {k}")
    return "\n\n".join(parts) if parts else "No changes in patch"


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


class CustomFormatter(logging.Formatter):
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


# ---------------------------------------------------------------------------
# Prompt loading
# ---------------------------------------------------------------------------

from prompts import _FALLBACK_PROMPTS  # noqa: E402


def _compile_prompt(template: str, variables: dict) -> str:
    return re.sub(
        r"\{\{(\w+)\}\}",
        lambda m: variables.get(m.group(1), m.group(0)),
        template,
    )


def get_prompt(name: str, version: int | None = None, variables: dict | None = None) -> str:
    """
    Fetches the prompt from Langfuse. Falls back to prompts.py if Langfuse is
    unreachable or USE_LOCAL_PROMPTS=true is set.
    """
    if os.getenv("USE_LOCAL_PROMPTS", "").lower() not in ("1", "true", "yes"):
        try:
            from tracing import langfuse_client

            prompt = langfuse_client.get_prompt(name, version=version)
            return prompt.compile(**(variables or {}))
        except Exception as e:
            log.warning(f"Langfuse prompt '{name}' unavailable ({e}). Using fallback.")

    fallback = _FALLBACK_PROMPTS.get(name)
    if fallback:
        return _compile_prompt(fallback, variables or {})

    raise RuntimeError(
        f"Prompt '{name}' not found in Langfuse and no fallback is defined. Add a fallback to prompts.py."
    )
