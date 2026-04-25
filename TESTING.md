# Testing Guide

## Overview
This project uses `pytest` with `pytest-asyncio` to validate the multi-agent SDLC workflow.
Tests are grouped by purpose and execution scope:

- `tests/unit/`: pure logic and utility tests with no external API or workflow execution.
- `tests/integration/`: workflow behavior and internal executor coordination, including mocked integrated paths for tools.
- `tests/llm/`: full agent tests that depend on the OpenAI client and other external integrations.

`poetry` is used to manage dependencies and run the test suite.

## Run all tests

```bash
poetry install
poetry run pytest
```

## Run specific categories

The test suite defines pytest markers in `pyproject.toml`:

- `unit`: Unit tests
- `integration`: Integration tests
- `llm`: LLM-dependent tests

Examples:

```bash
poetry run pytest -m unit
poetry run pytest -m integration
poetry run pytest -m llm
```

## Run individual tests

Run a single file:

```bash
poetry run pytest tests/llm/test_devops.py -v
```

Run a specific test function:

```bash
poetry run pytest tests/llm/test_devops.py::test_devops_configures_repo_in_integrated_mode -v
```

## Environment requirements for LLM tests

LLM tests depend on environment variables used by `config.py`:

- `OPENAI_API_KEY`
- `OPENAI_BASE_URL`
- `OPENAI_MODEL_NAME`


1. Install dependencies: `poetry install`
2. Run unit tests first: `poetry run pytest -m unit`
3. Run integration tests: `poetry run pytest -m integration`
4. Run LLM tests last: `poetry run pytest -m llm`

## Helpful commands

```bash
poetry run pytest --tb=short
poetry run pytest -q
```
