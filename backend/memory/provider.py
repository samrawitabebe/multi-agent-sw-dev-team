from typing import Any

from agent_framework import AgentSession, ContextProvider, SessionContext

from utils.logging import log


class ProjectMemoryProvider(ContextProvider):
    """Injects two kinds of project memory into each agent call before the LLM
    runs:

    - *Constitution* — fetched deterministically (filtered by metadata) and
      always injected. This is the project's standards document, written once
      at project creation and read on every agent call thereafter, so the
      agents do not need it duplicated in their system prompts.
    - *Notes* — semantic search over previously persisted project context
      (stack, structure, capabilities shipped). Best-effort, query-driven.

    The two are injected as separate instruction blocks so the agent can
    distinguish required policy (constitution) from accumulated context
    (notes).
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
        await self._inject_constitution(context)
        await self._inject_notes(context)

    async def _inject_constitution(self, context: SessionContext) -> None:
        try:
            results = await self._client.get_all(
                filters={
                    "AND": [
                        {"user_id": self._user_id},
                        {"metadata": {"category": "constitution"}},
                    ]
                },
                page=1,
                page_size=10,
            )
        except Exception as e:
            log.warning(f"ProjectMemoryProvider: constitution fetch failed ({e})")
            return
        memories = results.get("results", []) if isinstance(results, dict) else results
        if not memories:
            return
        text_blocks = [m["memory"] for m in memories if isinstance(m, dict) and m.get("memory")]
        if not text_blocks:
            return
        context.extend_instructions(
            f"{self.source_id}_constitution",
            "Project constitution (binding rules for this project):\n" + "\n\n".join(text_blocks),
        )

    async def _inject_notes(self, context: SessionContext) -> None:
        query = "\n".join(msg.text for msg in context.input_messages if msg and msg.text and msg.text.strip())
        if not query.strip():
            return
        try:
            results = await self._client.search(
                query=query,
                filters={"AND": [{"user_id": self._user_id}]},
                limit=5,
            )
        except Exception as e:
            log.warning(f"ProjectMemoryProvider: search failed ({e})")
            return
        memories = results.get("results", []) if isinstance(results, dict) else results
        if not memories:
            return
        # Filter out the constitution entries — they're already injected above.
        lines = []
        for m in memories:
            if not isinstance(m, dict):
                continue
            meta = m.get("metadata") or {}
            if meta.get("category") == "constitution":
                continue
            if m.get("memory"):
                lines.append(f"- {m['memory']}")
        if lines:
            context.extend_instructions(
                self.source_id,
                "Project context from previously deployed stories:\n" + "\n".join(lines),
            )

    async def after_run(
        self,
        *,
        agent: Any,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        pass
