import json
import uuid
from contextlib import contextmanager
from pathlib import Path

from agent_framework.observability import (
    configure_otel_providers,
    enable_instrumentation,
)
from dotenv import load_dotenv
from langfuse import get_client
from opentelemetry import trace as otel_trace

from models import HitlDecision, HitlRequest
from utils import log

load_dotenv(Path(__file__).resolve().parent / ".env")
langfuse_client = get_client()
if langfuse_client.auth_check():
    log.info("Langfuse client is authenticated and ready!")
else:
    log.error("Langfuse authentication failed. Please check your credentials and host.")


def setup_observability():
    configure_otel_providers()
    enable_instrumentation(enable_sensitive_data=True)
    log.info("Langfuse tracing enabled.")


@contextmanager
def workflow_run_span(session_id: str | None = None):
    """Yields (session_id, trace_id_hex) once the otel span is active."""
    tracer = otel_trace.get_tracer("sdlc-workflow")
    sid = session_id or str(uuid.uuid4())
    with tracer.start_as_current_span("sdlc-workflow-run") as span:
        trace_id_hex = format(span.get_span_context().trace_id, "032x")
        span.set_attribute("langfuse.session_id", sid)
        span.set_attribute("gen_ai.conversation.id", sid)
        yield sid, trace_id_hex


def langfuse_trace_url(trace_id_hex: str) -> str | None:
    from config import LANGFUSE_HOST, LANGFUSE_PROJECT_ID

    if not (LANGFUSE_HOST and LANGFUSE_PROJECT_ID):
        return None
    host = LANGFUSE_HOST.rstrip("/")
    return f"{host}/project/{LANGFUSE_PROJECT_ID}/traces?peek={trace_id_hex}"


def record_hitl_span(original: HitlRequest, response: HitlDecision) -> None:
    from models import HitlBulletsBlock, HitlKvBlock, HitlStoriesBlock, HitlTextBlock

    input_text = (
        f"Agent: {original.agent}\nReason: {original.reason}\nOptions: {', '.join(o.label for o in original.options)}"
    )
    for block in original.blocks:
        header = f"\n{block.title}:" if block.title else "\nContext:"
        if isinstance(block, HitlKvBlock):
            input_text += header + "\n" + "\n".join(f"  {it.key}: {it.value}" for it in block.items)
        elif isinstance(block, HitlTextBlock):
            input_text += header + "\n" + block.body
        elif isinstance(block, HitlBulletsBlock):
            input_text += header + "\n" + "\n".join(f"  - {it}" for it in block.items)
        elif isinstance(block, HitlStoriesBlock):
            input_text += (
                header
                + "\n"
                + "\n".join(f"  #{(s.issue_number or i + 1)} {s.title}" for i, s in enumerate(block.stories))
            )
    output_text = f"Choice: {response.label}"
    if response.guidance:
        output_text += f"\nGuidance: {response.guidance}"
    span = otel_trace.get_current_span()
    span.set_attribute(
        "gen_ai.input.messages", json.dumps([{"role": "user", "parts": [{"type": "text", "content": input_text}]}])
    )
    span.set_attribute(
        "gen_ai.output.messages",
        json.dumps([{"role": "assistant", "parts": [{"type": "text", "content": output_text}]}]),
    )
