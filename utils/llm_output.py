import re
from typing import Any


def last_assistant_text(response: Any) -> str | None:
    for msg in reversed(getattr(response, "messages", []) or []):
        if getattr(msg, "role", None) == "assistant":
            text = (getattr(msg, "text", "") or "").strip()
            if text:
                return text
    return None


def strip_fence(text: str) -> str:
    """Strip a ```json … ``` markdown fence around a JSON object — some models
    wrap structured output that way despite a JSON-only instruction."""
    fence = re.match(r"```(?:json)?\s*(\{.*\})\s*```", text.strip(), re.DOTALL)
    return fence.group(1) if fence else text
