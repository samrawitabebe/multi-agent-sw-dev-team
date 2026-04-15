# Project Constitution

This file defines the technology choices, coding standards, and rules that
govern every story generated and implemented in this project.

The Product Owner MUST embed the applicable rules from this document into every
user story's acceptance criteria. The Developer and Reviewer MUST enforce them.

---

## Tech Stack

| Layer       | Technology                          |
|-------------|-------------------------------------|
| Language    | Python 3.12                         |
| Web API     | FastAPI                             |
| ASGI server | Uvicorn (`uvicorn main:app`)        |
| Validation  | Pydantic v2 models                  |
| Database    | SQLite (development)                |
| ORM         | SQLAlchemy 2.x (async where needed) |
| Testing     | pytest + httpx (async test client)  |
| Packaging   | `requirements.txt` (pip)            |

---

## File Structure Rules

- All route handlers live in `routers/` (one file per resource, e.g. `routers/todos.py`)
- Database models live in `models.py`
- Database session/engine setup lives in `database.py`
- The FastAPI app instance is created in `main.py`
- Tests live in `tests/` and mirror the source layout (e.g. `tests/test_todos.py`)
- Every module that has logic MUST have a corresponding test file

---

## API Design Rules

- Every endpoint MUST have a Pydantic request model AND a Pydantic response model
- Response models MUST NOT expose internal fields (e.g. hashed passwords)
- Use HTTP status codes correctly:
  - `201 Created` for POST that creates a resource
  - `200 OK` for GET / PUT / PATCH
  - `204 No Content` for DELETE
  - `404 Not Found` when a resource does not exist
  - `422 Unprocessable Entity` for validation errors (FastAPI default)
- Router prefix convention: `/api/v1/<resource>` (e.g. `/api/v1/todos`)
- Use plural nouns for resource names (`/todos`, not `/todo`)

---

## Coding Standards

- No global mutable state — use FastAPI dependency injection (`Depends`)
- Database sessions are injected via `get_db()` dependency, never instantiated inline
- All I/O-bound operations use `async def`
- Type annotations are required on every function signature
- Do NOT use `Any` as a type annotation
- Maximum function length: 40 lines; extract helpers if exceeded
- No bare `except:` — always catch a specific exception type

---

## Testing Rules

- Every new endpoint MUST have at least:
  - One test for the happy path
  - One test for a not-found / invalid input case
- Use `TestClient` from `httpx` with the FastAPI app as the ASGI transport
- Tests must be runnable with `pytest -v` from the project root with no extra setup
- Do not mock the database in tests — use an in-memory SQLite database

---

## What to Do

- Start every story by reading this constitution and the project memory (mem0)
- Always check whether a file already exists before adding it to `added`
- Keep each story's scope minimal and independently deployable
- Include `requirements.txt` in the first story that introduces dependencies

## What NOT to Do

- Do NOT use Flask, Django, or any framework other than FastAPI
- Do NOT use synchronous SQLAlchemy sessions in async route handlers
- Do NOT hardcode configuration values — use environment variables where needed
- Do NOT generate placeholder or TODO comments in production code
- Do NOT create stories for features that already exist in the deployed codebase
- Do NOT use `print()` for logging — use Python's `logging` module