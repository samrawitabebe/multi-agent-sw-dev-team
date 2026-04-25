from typing import Any

from agent_framework import AgentSession, ContextProvider, SessionContext

from utils.logging import log


class ProjectMemoryProvider(ContextProvider):
    """Injects relevant project memories into each agent call before the LLM runs."""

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
        pass
