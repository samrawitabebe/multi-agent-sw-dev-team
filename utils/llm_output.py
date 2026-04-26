"""Helpers for working with raw LLM output from `agent_framework`."""

import re
from typing import Any


def last_assistant_text(response: Any) -> str | None:
    """Return the last non-empty assistant message text from an AgentResponse."""
    for msg in reversed(getattr(response, "messages", []) or []):
        if getattr(msg, "role", None) == "assistant":
            text = (getattr(msg, "text", "") or "").strip()
            if text:
                return text
    return None


def strip_fence(text: str) -> str:
    """Remove an optional ```json … ``` fence around a JSON object."""
    fence = re.match(r"```(?:json)?\s*(\{.*\})\s*```", text.strip(), re.DOTALL)
    return fence.group(1) if fence else text
