import pytest

import config  # noqa: F401 — must precede tracing import so .env is loaded before Langfuse client init
from tracing import setup_observability, workflow_run_span


@pytest.fixture(scope="session", autouse=True)
def _enable_langfuse():
    setup_observability()


@pytest.fixture(autouse=True)
def _langfuse_trace():
    with workflow_run_span():
        yield
