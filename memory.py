"""
ProjectMemory — mem0-backed memory layer for the SDLC multi-agent system.

Scoping:
  user_id = sanitised project name  (all agents share the same project memories)
"""

import re
from typing import Any

from agent_framework import AgentSession, ContextProvider, SessionContext

from config import MEM0_API_KEY
from utils import log


def _sanitise(project_name: str) -> str:
    """Sanitise project name for use as mem0 user_id (max 64 chars)."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", project_name).lower()[:64]


class ProjectMemoryProvider(ContextProvider):
    """
    Injects relevant project memories into each agent call before the LLM runs.

    before_run: searches mem0 using the current input as a query and extends
    the agent's system instructions with matching memories so the agent can
    reference the established tech stack, file structure, and deployed history.

    after_run: intentionally empty. Memories are stored explicitly via
    ProjectMemory.store() only after a story is successfully deployed.
    """

    def __init__(self, source_id: str, mem0_client: Any, user_id: str) -> None:
        super().__init__(source_id)
        self._client = mem0_client
        self._user_id = user_id

    async def before_run(
        self,
        *,
        agent: Any,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        """Search mem0 and inject relevant project memories as instructions."""
        query = "\n".join(msg.text for msg in context.input_messages if msg and msg.text and msg.text.strip())
        if not query.strip():
            return

        try:
            results = await self._client.search(
                query=query,
                filters={"AND": [{"user_id": self._user_id}]},
                limit=5,
            )
            memories = results.get("results", []) if isinstance(results, dict) else results
            if not memories:
                return
            lines = "\n".join(f"- {m['memory']}" for m in memories if m.get("memory"))
            if lines:
                context.extend_instructions(
                    self.source_id,
                    f"Project context from previously deployed stories:\n{lines}",
                )
        except Exception as e:
            log.warning(f"ProjectMemoryProvider: search failed ({e})")

    async def after_run(
        self,
        *,
        agent: Any,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        """Intentionally empty — storage happens in ProjectMemory.store()."""


class ProjectMemory:
    """
    Mem0 memory layer scoped to a single project.

    Use context_providers_for(agent_name) to get the list to pass to Agent.
    Call store(state) after a story is successfully deployed.
    """

    def __init__(self, project_name: str):
        self.project_name = project_name
        self._user_id = _sanitise(project_name)
        self._client = None
        self._enabled = False
        self._init()

    def _init(self) -> None:
        if not MEM0_API_KEY:
            log.warning("ProjectMemory: MEM0_API_KEY not set — memory disabled. Add MEM0_API_KEY to .env to enable.")
            return
        try:
            from mem0 import AsyncMemoryClient

            self._client = AsyncMemoryClient(api_key=MEM0_API_KEY)
            self._enabled = True
            log.info(f"ProjectMemory: enabled for project '{self._user_id}'")
        except ImportError:
            log.warning("ProjectMemory: mem0ai not installed. Run: pip install mem0ai")
        except Exception as e:
            log.warning(f"ProjectMemory: failed to initialise ({e})")

    def context_providers_for(self, agent_name: str) -> list:
        """
        Return a list containing a ProjectMemoryProvider for the given agent.
        Returns an empty list if memory is disabled so Agent() receives [].

        Usage:
            Agent(..., context_providers=memory.context_providers_for("DeveloperAgent"))
        """
        if not self._enabled:
            return []
        return [
            ProjectMemoryProvider(
                source_id=f"project_memory_{agent_name.lower()}",
                mem0_client=self._client,
                user_id=self._user_id,
            )
        ]

    async def store(self, state) -> None:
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
                line for line in state.execution_result.smoke_output.splitlines() if line.startswith("SMOKE")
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
            await self._client.add(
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

    async def reset(self) -> None:
        """Delete all memories for this project. Call before a fresh workflow run."""
        if not self._enabled:
            return
        try:
            await self._client.delete_all(user_id=self._user_id)
            log.info(f"ProjectMemory: cleared memories for '{self._user_id}'")
        except Exception as e:
            log.warning(f"ProjectMemory: reset failed ({e})")
