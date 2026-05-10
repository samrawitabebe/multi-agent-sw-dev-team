"""Resilience tests covering the controlled-fallback paths described in
Chapter 5. These exercise the deterministic guards around LLM behaviour
without calling any LLM."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from agents.product_owner import ProductOwner
from models import Backlog, HitlRequest, UserStory
from utils.llm_output import last_assistant_json


def _backlog(n: int) -> Backlog:
    return Backlog(
        stories=[UserStory(title=f"Story {i + 1}", description=f"d{i + 1}", acceptance_criteria=[]) for i in range(n)]
    )


def _ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.get_state.return_value = None
    ctx.send_message = AsyncMock()
    return ctx


@pytest.mark.unit
@pytest.mark.asyncio
async def test_product_owner_thin_backlog_emits_hitl_request():
    """R1 — under-specified goal path. When the backlog is below the
    minimum, the agent must emit a HitlRequest, not silently forward the
    short backlog."""
    po = ProductOwner.__new__(ProductOwner)
    po.id = "ProductOwner"
    ctx = _ctx()
    await po._emit_or_gate(_backlog(2), goal="Build me an API.", ctx=ctx)

    ctx.send_message.assert_awaited_once()
    sent = ctx.send_message.await_args.args[0]
    assert isinstance(sent, HitlRequest)
    assert sent.return_to == "ProductOwner"
    labels = [opt.label for opt in sent.options]
    assert "Proceed" in labels and "Regenerate" in labels and "Abort" in labels


@pytest.mark.unit
@pytest.mark.asyncio
async def test_product_owner_full_backlog_forwards_directly():
    """Sanity counterpart: a backlog of >= MIN_STORIES is forwarded
    without a Human Gate."""
    po = ProductOwner.__new__(ProductOwner)
    po.id = "ProductOwner"
    ctx = _ctx()
    await po._emit_or_gate(_backlog(5), goal="Goal.", ctx=ctx)

    ctx.send_message.assert_awaited_once()
    sent = ctx.send_message.await_args.args[0]
    assert isinstance(sent, Backlog)
    assert len(sent.stories) == 5


@pytest.mark.unit
def test_last_assistant_json_rejects_malformed_blob():
    """R3 — forced malformed output. The JSON extractor must return None
    rather than raising when the assistant emits something unparseable."""
    response = MagicMock()
    response.messages = [
        MagicMock(role="assistant", text="Sorry, I couldn't comply. {oops malformed"),
    ]
    assert last_assistant_json(response, required_keys=("is_approved", "feedback")) is None


@pytest.mark.unit
def test_last_assistant_json_skips_unrelated_json():
    """The required_keys filter should skip JSON blobs that aren't the
    structured output we want (e.g. tool-call argument echoes)."""
    response = MagicMock()
    response.messages = [
        MagicMock(role="assistant", text=json.dumps({"owner": "x", "repo": "y", "path": "z"})),
        MagicMock(role="assistant", text=json.dumps({"is_approved": True, "feedback": "ok"})),
    ]
    text = last_assistant_json(response, required_keys=("is_approved", "feedback"))
    assert text is not None
    assert json.loads(text)["is_approved"] is True


@pytest.mark.unit
def test_last_assistant_json_returns_none_on_empty_history():
    response = MagicMock()
    response.messages = []
    assert last_assistant_json(response, required_keys=("is_approved",)) is None
