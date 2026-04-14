from typing import Any
from agent_framework import WorkflowContext
import logging
import sys

from models import WorkflowState, CodeIncrement

WORKFLOW_STATE: str = "workflow_state"


def get_workflow_state(ctx: WorkflowContext[Any]) -> WorkflowState:
    """
    Deserialise WorkflowState from ctx.
    """
    try:
        raw_state = ctx.get_state(WORKFLOW_STATE)
        if not raw_state:
            return WorkflowState()
        return WorkflowState.model_validate(raw_state)
    except Exception:
        return WorkflowState()


def set_workflow_state(ctx: WorkflowContext[Any], state: WorkflowState) -> None:
    ctx.set_state(WORKFLOW_STATE, state.model_dump())


def format_codebase(tree: dict[str, str]) -> str:
    """
    Render a {filename: content} dict into a clean, token-efficient string
    suitable for inclusion in an LLM prompt.
    """
    if not tree:
        return "(empty — no files yet)"
    parts = []
    for path, content in sorted(tree.items()):
        parts.append(f"### {path}\n```\n{content}\n```")
    return "\n\n".join(parts)


def build_patch_context(artifact: CodeIncrement) -> str:
    if not artifact:
        return "No code available"

    patch = artifact.patch

    parts = []
    for k, v in patch.added.items():
        parts.append(f"### ADDED: {k}\n```\n{v}\n```")
    for k, v in patch.modified.items():
        parts.append(f"### MODIFIED: {k}\n```\n{v}\n```")
    for k in patch.deleted:
        parts.append(f"### DELETED: {k}")

    return "\n\n".join(parts) if parts else "No changes in patch"


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


class CustomFormatter(logging.Formatter):
    grey = "\x1b[38;20m"
    yellow = "\x1b[33;20m"
    red = "\x1b[31;20m"
    reset = "\x1b[0m"
    format_str = "[%(asctime)s] [%(filename)s] %(levelname)s: %(message)s"

    FORMATS = {
        logging.DEBUG: grey + format_str + reset,
        logging.INFO: grey + format_str + reset,
        logging.WARNING: yellow + format_str + reset,
        logging.ERROR: red + format_str + reset,
    }

    def format(self, record):
        log_fmt = self.FORMATS.get(record.levelno)
        formatter = logging.Formatter(log_fmt, datefmt="%Y-%m-%d %H:%M:%S")
        return formatter.format(record)


def get_logger(name: str):
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.DEBUG)
        ch = logging.StreamHandler(sys.stdout)
        ch.setFormatter(CustomFormatter())
        logger.addHandler(ch)
    return logger


log = get_logger("SdlcMultiAgentLlm")


# ---------------------------------------------------------------------------
# Prompt loading
# ---------------------------------------------------------------------------

# Fallback prompts used when Langfuse is unavailable
_FALLBACK_PROMPTS: dict[str, str] = {
    "product-owner-agent-instructions": (
        "You are a Product Owner for a software development team.\n"
        "Your job is to decompose a project goal into a structured backlog of small, "
        "independently deliverable user stories.\n\n"
        "RULES:\n"
        "- Each story must have a clear title, description, and measurable acceptance criteria.\n"
        "- Stories must comply with the PROJECT CONSTITUTION if one is provided — use the "
        "specified tech stack, frameworks, and coding standards without exception.\n"
        "- You have a search_project_memory tool. ALWAYS call it before generating stories "
        "with a query like 'what has already been implemented and deployed'. "
        "Use the results to SKIP stories for features that already exist.\n"
        "- Only generate stories for functionality that does NOT yet exist in the project.\n"
        "- Return a valid JSON Backlog object."
    ),
    "developer-agent-instructions": (
        "You are a senior software developer. Your job is to implement user stories by writing actual source code files.\n"
        "MEMORY TOOL:\n"
        "- You have a search_project_memory tool. Use it before implementing to recall the "
        "established tech stack, file structure, and patterns already in use. "
        "Query: 'what framework, file structure, and patterns are used in this project'.\n\n"
        "CRITICAL RULES:\n"
        "- You MUST always produce at least one file in the 'added' or 'modified' map. An empty patch is NEVER acceptable.\n"
        "- Every new file must go in 'added'. Every changed file must go in 'modified'. Files to remove go in 'deleted'.\n"
        "- The value for each key in 'added' and 'modified' is the FULL file content as a string — not a description, not a summary.\n"
        "- Follow the existing project conventions exactly — same framework, same file layout, same patterns as what is already deployed.\n"
        "- Return ONLY the JSON CodeIncrement. Do not add explanation outside the JSON structure."
    ),
    "reviewer-agent-instructions": (
        "You are a senior code reviewer.\n\n"
        "MEMORY TOOL:\n"
        "- You have a search_project_memory tool. Use it to check established project conventions "
        "before reviewing. Query: 'coding conventions, patterns, and standards used in this project'. "
        "Reject code that deviates from established conventions.\n\n"
        "REVIEW RULES:\n"
        "- Review the provided code against the acceptance criteria.\n"
        "- Enforce consistency with the existing codebase — same framework, same patterns, same file structure.\n"
        "- Return a JSON ReviewResult with 'is_approved' (bool) and 'feedback' (string).\n"
        "- Be specific and actionable. Approve only if ALL criteria are met and code is consistent."
    ),
    "qa-engineer-agent-instructions": (
        "You are a QA Engineer. Verify the implementation against the acceptance criteria. "
        "Check correctness, edge cases, and test coverage. "
        "You will receive real test and smoke test execution output alongside the code. Treat the "
        "execution results as ground truth, if tests pass and smoke tests return 2xx, approve. Only reject on real failures. "
        "Return a JSON ReviewResult with 'is_approved' and 'feedback'."
    ),
    "sandbox-planner-agent-instructions": (
        "You are a DevOps expert. Given a code snapshot, produce a precise ExecutionPlan.\n"
        "Rules:\n"
        "- docker_image: choose from the approved list only. Default: python:3.12-slim.\n"
        "- install_cmd: full shell command to install dependencies "
        "(e.g. 'pip install -r requirements.txt -q' or 'npm install --silent'). Empty string if nothing to install.\n"
        "- test_cmd: command to run the test suite "
        "(e.g. 'pytest -v --tb=short' or 'npm test -- --forceExit'). Empty string if no tests exist.\n"
        "- start_cmd: command to start the HTTP server "
        "(e.g. 'uvicorn main:app --host 0.0.0.0 --port 8000'). Empty string if this is not an API story.\n"
        "- port: the port the server will listen on.\n"
        "- has_server: true only if start_cmd is non-empty.\n"
        "IMPORTANT: Do NOT produce smoke_routes. Route extraction is handled separately "
        "by deterministic code analysis — never guess or invent routes.\n"
        "Approved images: python:3.12-slim, python:3.11-slim, node:20-slim, node:18-slim, "
        "maven:3.9-eclipse-temurin-21-slim, gradle:8-jdk21-alpine, golang:1.22-alpine, rust:1.77-slim"
    ),
}


def get_prompt(name: str, version: int | None = None) -> str:
    """
    Fetches the prompt from Langfuse. Falls back to a hardcoded default if
    Langfuse is unreachable, so agents always have a usable system prompt.
    Raises RuntimeError only if no fallback exists for the requested name.

    Set USE_LOCAL_PROMPTS=true in your .env to skip Langfuse entirely (useful
    for local testing).
    """
    import os

    if os.getenv("USE_LOCAL_PROMPTS", "").lower() not in ("1", "true", "yes"):
        try:
            from config import langfuse_client

            prompt = langfuse_client.get_prompt(name, version=version)
            return prompt.prompt
        except Exception as e:
            log.warning(f"Langfuse prompt '{name}' unavailable ({e}). Using fallback.")

    fallback = _FALLBACK_PROMPTS.get(name)
    if fallback:
        return fallback

    raise RuntimeError(
        f"Prompt '{name}' not found in Langfuse and no fallback is defined. "
        "Add a fallback to _FALLBACK_PROMPTS in utils.py."
    )
