# frontend

React + Vite + TypeScript UI for the SDLC orchestrator. Talks to the backend
over HTTP (run kickoff, HITL submit) and Server-Sent Events (live workflow
feed).

## Setup

```bash
npm install
```

## Running

```bash
npm run dev      # → http://localhost:5173
```

The dev server proxies `/api` and `/health` to `http://localhost:8000`. Start
the backend first (see [`../backend/README.md`](../backend/README.md)).

## Layout

```
frontend/
├── src/
│   ├── api.ts                    Typed fetch + EventSource client
│   ├── App.tsx                   Top-level router (form ↔ run view)
│   └── components/
│       ├── StartForm.tsx         New / continue, mode picker, kickoff form
│       ├── RunView.tsx           Live event feed + status header
│       ├── EventRow.tsx          One workflow event line
│       └── HitlPrompt.tsx        Inline prompt for human-in-the-loop gates
├── index.html
├── vite.config.ts                Vite + Tailwind v4 + /api proxy
└── package.json
```

## Build

```bash
npm run build    # type-check + production bundle to dist/
npm run preview  # serve the production bundle locally
```
