"""
ProjectMemory — mem0-backed memory layer for the SDLC multi-agent system.

MCP pattern: agents receive search_project_memory / search_deployment_memory
as function tools. The LLM decides autonomously when to call them.

Tool calling requires the vLLM server to be started with:
  --enable-auto-tool-choice --tool-call-parser llama4_pythonic

If the server does not support tool calling, set MEMORY_TOOLS_ENABLED=false
in .env to disable tool registration.
"""

import re
from typing import Annotated

from pydantic import Field

from utils import log
from config import MEM0_API_KEY, MEMORY_TOOLS_ENABLED


def _sanitise(project_name: str) -> str:
    """Sanitise project name for use as mem0 user_id (max 64 chars)."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", project_name).lower()[:64]


class ProjectMemory:
    """
    Mem0 memory layer scoped to a single project.
    """

    def __init__(self, project_name: str):
        self.project_name = project_name
        self._user_id = _sanitise(project_name)
        self._client = None
        self._enabled = False
        self.tools_enabled = MEMORY_TOOLS_ENABLED
        self._init()

        if not self.tools_enabled:
            log.warning(
                "ProjectMemory: tool calling disabled (MEMORY_TOOLS_ENABLED=false). "
                "Set --enable-auto-tool-choice --tool-call-parser llama4_pythonic "
                "on the vLLM server and set MEMORY_TOOLS_ENABLED=true to enable."
            )

    def _init(self) -> None:
        if not MEM0_API_KEY:
            log.warning(
                "ProjectMemory: MEM0_API_KEY not set — memory disabled. "
                "Add MEM0_API_KEY to .env to enable."
            )
            return
        try:
            from mem0 import MemoryClient

            self._client = MemoryClient(api_key=MEM0_API_KEY)
            self._enabled = True
            log.info(f"ProjectMemory: enabled for project '{self._user_id}'")
        except ImportError:
            log.warning("ProjectMemory: mem0ai not installed. Run: pip install mem0ai")
        except Exception as e:
            log.warning(f"ProjectMemory: failed to initialise ({e})")

    def agent_tools(self) -> list:
        """Return [search_project_memory] if tools enabled, else []."""
        return [self.search_project_memory] if self.tools_enabled else []

    def devops_tools(self) -> list:
        """Return [search_deployment_memory] if tools enabled, else []."""
        return [self.search_deployment_memory] if self.tools_enabled else []

    def search_project_memory(
        self,
        query: Annotated[
            str,
            Field(
                description=(
                    "Search for relevant context from previously deployed stories. "
                    "Use this to recall the tech stack, file structure, established "
                    "patterns, conventions, and what has already been implemented "
                    "before writing or reviewing code."
                )
            ),
        ],
    ) -> str:
        """
        Search project memory for context relevant to the current task.

        Returns facts from previously deployed stories such as the tech stack,
        file structure, coding conventions, and implemented endpoints.
        """
        if not self._enabled:
            return ""
        try:
            results = self._client.search(
                query=query,
                filters={"AND": [{"user_id": self._user_id}]},
                limit=5,
            )
            memories = results.get("results", [])
            if not memories:
                return "(no relevant project memories found)"
            lines = [f"- {m['memory']}" for m in memories]
            return "Project context from previous stories:\n" + "\n".join(lines)
        except Exception as e:
            log.warning(f"ProjectMemory: search_project_memory failed ({e})")
            return ""

    def search_deployment_memory(
        self,
        query: Annotated[
            str,
            Field(
                description=(
                    "Search for deployment context from previously deployed stories. "
                    "Use this to recall CI/CD pipeline configuration, GitHub repo details, "
                    "environment variables, deployment targets, infrastructure decisions, "
                    "and what services or endpoints are already live."
                )
            ),
        ],
    ) -> str:
        """
        Search project memory for deployment-relevant context.

        Returns facts about previously deployed infrastructure such as
        CI/CD configuration, environment setup, and deployed endpoints.
        """
        if not self._enabled:
            return ""
        try:
            results = self._client.search(
                query=query,
                filters={"AND": [{"user_id": self._user_id}]},
                limit=5,
            )
            memories = results.get("results", [])
            if not memories:
                return "(no relevant deployment memories found)"
            lines = [f"- {m['memory']}" for m in memories]
            return "Deployment context from previous stories:\n" + "\n".join(lines)
        except Exception as e:
            log.warning(f"ProjectMemory: search_deployment_memory failed ({e})")
            return ""

    def store(self, state) -> None:
        """Extract and store project knowledge from a deployed story."""
        if not self._enabled or not state.current_story:
            return

        story = state.current_story
        artifact = state.artifact

        files_added = list(artifact.patch.added.keys()) if artifact else []
        files_modified = list(artifact.patch.modified.keys()) if artifact else []

        code_sample = ""
        if artifact:
            samples = []
            for fname, content in {
                **artifact.patch.added,
                **artifact.patch.modified,
            }.items():
                samples.append(f"{fname}:\n{content[:300]}")
            code_sample = "\n\n".join(samples[:3])

        smoke_summary = ""
        if state.execution_result:
            smoke_lines = [
                line
                for line in state.execution_result.smoke_output.splitlines()
                if line.startswith("SMOKE")
            ]
            smoke_summary = ", ".join(smoke_lines) or "(smoke tests skipped)"

        messages = [
            {
                "role": "user",
                "content": (
                    f"Story deployed: '{story.title}'\n"
                    f"Description: {story.description}\n"
                    f"Files added: {files_added}\n"
                    f"Files modified: {files_modified}\n"
                    f"Code sample:\n{code_sample}\n"
                    f"Smoke results: {smoke_summary}\n"
                    f"Revisions needed: {state.revision_count}"
                ),
            },
            {
                "role": "assistant",
                "content": (
                    f"Stored. '{story.title}' deployed. "
                    "I'll remember the tech decisions, file structure, "
                    "and patterns from this story for future reference."
                ),
            },
        ]

        try:
            self._client.add(
                messages,
                user_id=self._user_id,
                metadata={
                    "story": story.title,
                    "revision_count": state.revision_count,
                },
            )
            log.info(f"ProjectMemory: stored memories for '{story.title}'")
        except Exception as e:
            log.warning(f"ProjectMemory: store failed ({e})")

    def reset(self) -> None:
        """Delete all memories for this project. Call between workflow runs."""
        if not self._enabled:
            return
        try:
            self._client.delete_all(user_id=self._user_id)
            log.info(f"ProjectMemory: cleared memories for '{self._user_id}'")
        except Exception as e:
            log.warning(f"ProjectMemory: reset failed ({e})")
