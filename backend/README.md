# backend

Python workflow + FastAPI server. Orchestrates agents (ProductOwner, Developer,
Reviewer, QA, DevOps) via [agent-framework], with HITL gates and end-of-project
memory persistence via mem0.

## Setup

```bash
poetry install
cp .env.example .env   # fill in OPENAI_API_KEY, GITHUB_TOKEN, etc.
```

## Running

**CLI:**
```bash
poetry run python main.py
```

**Web server (for the frontend):**
```bash
poetry run uvicorn api.app:app --reload --port 8000
```

Runtime data (`repo/`, `deploy/`, `.checkpoints/`) lives at the project root,
outside the watched tree, so the workflow's writes don't trigger reloads
mid-run.

## Layout

```
backend/
├── agents/           Agent executors (ProductOwner, Developer, …)
├── api/              FastAPI app, routes, run registry, schemas
├── hitl/             Human-in-the-loop primitives + terminal prompt
├── memory/           mem0 wrapper (project notes for future runs)
├── prompts/          Prompt library + Langfuse-backed loader
├── repos/            Local Git-like repo + GitHub MCP wrapper
├── sandbox/          Docker exec + runtime profiles
├── tests/            unit / integration / llm
├── tools/            MCP tool factories
├── utils/            Generic helpers
├── config.py         Env vars, paths, OpenAI client factory
├── main.py           CLI entry
├── models.py         Shared Pydantic types (workflow messages)
├── tracing.py        Observability bootstrap (Langfuse)
└── workflow.py       Workflow builder + event stream
```

## API

| Method | Path                            | Notes                                  |
| ------ | ------------------------------- | -------------------------------------- |
| POST   | `/api/runs`                     | Start a run. Body: `project_name`, `requirement`, `mode` (`local`/`integrated`). |
| GET    | `/api/runs/{run_id}/events`     | SSE stream of workflow events.         |
| POST   | `/api/runs/{run_id}/hitl`       | Resolve a pending HITL request.        |
| GET    | `/health`                       | Liveness check.                        |

## Tests

```bash
poetry run pytest                    # unit + integration (LLM excluded)
poetry run pytest -m unit
poetry run pytest -m integration
poetry run pytest -m llm             # requires API keys + Docker
```

[agent-framework]: https://github.com/microsoft/agent-framework
