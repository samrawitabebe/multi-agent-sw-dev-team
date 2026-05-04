import os
import re

from utils.logging import log


def _compile_prompt(template: str, variables: dict) -> str:
    return re.sub(
        r"\{\{(\w+)\}\}",
        lambda m: variables.get(m.group(1), m.group(0)),
        template,
    )


def get_prompt(name: str, version: int | None = None, variables: dict | None = None) -> str:
    if os.getenv("USE_LOCAL_PROMPTS", "").lower() not in ("1", "true", "yes"):
        try:
            from tracing import langfuse_client

            prompt = langfuse_client.get_prompt(name, version=version)
            return prompt.compile(**(variables or {}))
        except Exception as e:
            log.warning(f"Langfuse prompt '{name}' unavailable ({e}). Using fallback.")

    from prompts.library import _FALLBACK_PROMPTS

    fallback = _FALLBACK_PROMPTS.get(name)
    if fallback:
        return _compile_prompt(fallback, variables or {})

    raise RuntimeError(
        f"Prompt '{name}' not found in Langfuse and no fallback is defined. Add a fallback to prompts/library.py."
    )


def load_project_standards(caller: str, project_name: str | None = None) -> str:
    from standards_store import resolve_path

    path = resolve_path(project_name)
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    log.warning(f"{caller}: no standards file found — proceeding without project constitution.")
    return ""
