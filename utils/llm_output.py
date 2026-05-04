import re
from typing import Any


def last_assistant_text(response: Any) -> str | None:
    for msg in reversed(getattr(response, "messages", []) or []):
        if getattr(msg, "role", None) == "assistant":
            text = (getattr(msg, "text", "") or "").strip()
            if text:
                return text
    return None


def last_assistant_json(response: Any) -> str | None:
    """Walk assistant messages newest-first, return the first that contains
    a JSON object — either as the whole stripped text, or embedded inside
    surrounding prose (`"All done. Here it is:\\n\\n{...}"`).

    Defensive against models that emit scaffolding/thinking text alongside
    the structured output. Caller is still responsible for `model_validate_json`.
    """
    for msg in reversed(getattr(response, "messages", []) or []):
        if getattr(msg, "role", None) != "assistant":
            continue
        text = (getattr(msg, "text", "") or "").strip()
        if not text:
            continue
        candidate = strip_fence(text).strip()
        if candidate.startswith("{") and candidate.endswith("}"):
            return candidate
        first = candidate.find("{")
        last = candidate.rfind("}")
        if first != -1 and last > first:
            return candidate[first : last + 1]
    return None


def strip_fence(text: str) -> str:
    """Strip a ```json … ``` markdown fence around a JSON object — some models
    wrap structured output that way despite a JSON-only instruction."""
    fence = re.match(r"```(?:json)?\s*(\{.*\})\s*```", text.strip(), re.DOTALL)
    return fence.group(1) if fence else text
