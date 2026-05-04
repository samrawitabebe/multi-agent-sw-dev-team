# multi-agent-sw-dev-team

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
# terminal 1
cd backend && poetry install
poetry run uvicorn api.app:app --reload --port 8000

# terminal 2
cd frontend && npm install
npm run dev
```

Open http://localhost:5173.

CLI mode (no UI) is also supported:

```bash
cd backend && poetry run python main.py
```
