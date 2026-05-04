import json
import re
from typing import Any


def last_assistant_text(response: Any) -> str | None:
    for msg in reversed(getattr(response, "messages", []) or []):
        if getattr(msg, "role", None) == "assistant":
            text = (getattr(msg, "text", "") or "").strip()
            if text:
                return text
    return None


def last_assistant_json(response: Any, *, required_keys: tuple[str, ...] = ()) -> str | None:
    """Walk assistant messages newest-first, return the first JSON object that
    matches the caller's expected shape.

    A "JSON object" is either the whole stripped message text, or an embedded
    `{...}` substring (handles `"All done. Here it is:\\n\\n{...}"` cases).
    When `required_keys` is given, the parsed dict must contain every key —
    use this to skip tool-call argument blobs the model sometimes emits as
    free text (e.g. `{"owner": ..., "repo": ..., "path": ...}`) when those
    keys don't match the structured output you actually want.

    Caller is still responsible for `model_validate_json` on the result.
    """
    for msg in reversed(getattr(response, "messages", []) or []):
        if getattr(msg, "role", None) != "assistant":
            continue
        text = (getattr(msg, "text", "") or "").strip()
        if not text:
            continue
        candidate = strip_fence(text).strip()
        if not (candidate.startswith("{") and candidate.endswith("}")):
            first = candidate.find("{")
            last = candidate.rfind("}")
            if first == -1 or last <= first:
                continue
            candidate = candidate[first : last + 1]
        if required_keys:
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if not isinstance(parsed, dict):
                continue
            if not all(k in parsed for k in required_keys):
                continue
        return candidate
    return None


def strip_fence(text: str) -> str:
    """Strip a ```json … ``` markdown fence around a JSON object — some models
    wrap structured output that way despite a JSON-only instruction."""
    fence = re.match(r"```(?:json)?\s*(\{.*\})\s*```", text.strip(), re.DOTALL)
    return fence.group(1) if fence else text
