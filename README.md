# Multi-Agent SDLC Orchestrator

A multi-agent SDLC orchestrator. ProductOwner → Developer → Reviewer → QA →
DevOps, with human-in-the-loop gates at risky steps and end-of-project memory
persistence via mem0.

Runs in two modes:

- **Local** — sandboxed builds via Docker, no external services.
- **Integrated** — real GitHub PRs, CI, and Actions-driven deploys via the GitHub MCP server.

## Layout

```
multi-agent-sw-dev-team/
├── backend/        Python workflow + FastAPI server  (see backend/README.md)
├── frontend/       React + Vite UI                   (see frontend/README.md)
├── repo/           Local repo workflow commits to (gitignored)
├── deploy/         Built docker tars + reports       (gitignored)
└── .checkpoints/   Workflow checkpoints              (gitignored)
```

## Quickstart

```bash
# Backend
cd backend && poetry install

# Frontend (optional — CLI mode works without it)
cd frontend && npm install
```

## Running

### Operator UI (recommended)

```bash
# Terminal 1 — backend
cd backend && poetry run uvicorn api.app:app --reload --port 8000

# Terminal 2 — frontend
cd frontend && npm run dev
```

Open http://localhost:5173. Enter a project goal, choose local or
integrated mode, and launch.

### CLI mode

```bash
cd backend && poetry run python main.py
```

## Evaluation

To reproduce the local-mode reference suite:

```bash
cd backend
OPENAI_MODEL_NAME=gpt-oss-120b CODER_MODEL=deepseek-v4-pro \
    poetry run python scripts/eval.py --tasks t1 t2 t3 t4 t5 t6 --runs 3
```

Results are written to `runs/` as CSV. For integrated mode, set
`GITHUB_TOKEN` and `GITHUB_OWNER` and pass `--mode integrated`.

## Tests

```bash
cd backend && poetry run pytest tests/ -q
```

All 94 tests (86 unit + 8 integration) must pass.

## License

See `LICENSE`.