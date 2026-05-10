import re

from agent_framework import Agent
from agent_framework.openai import OpenAIChatCompletionClient

from memory.provider import ProjectMemoryProvider
from prompts import get_prompt
from utils.formatters import format_codebase
from utils.llm_output import last_assistant_text
from utils.logging import log


def _sanitise(project_name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", project_name).lower()[:64]


class ProjectMemory:
    def __init__(self, project_name: str, mode: str = "local"):
        # Memory is scoped by (project, mode) — local and integrated worlds
        # diverge (different repos, different commit histories), so we keep
        # them as separate mem0 user_ids to avoid cross-mode hallucinations.
        self.project_name = project_name
        self.mode = mode
        self._user_id = _sanitise(f"{project_name}--{mode}")
        self._client = None
        self._enabled = False
        # Whether the project's constitution is already stored in this
        # memory namespace. Set by the workflow at run start (see
        # `workflow.py:stream_sdlc_workflow`). Used by agents to decide
        # whether to embed the constitution in their system prompt or
        # rely on the memory provider to inject it.
        self.has_constitution: bool = False
        self._init()

    def _init(self) -> None:
        from config import MEM0_API_KEY

        if not MEM0_API_KEY:
            log.warning("ProjectMemory: MEM0_API_KEY not set — memory disabled.")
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

    @property
    def enabled(self) -> bool:
        return self._enabled

    def providers_for(self, agent_name: str) -> list:
        if not self._enabled:
            return []
        return [
            ProjectMemoryProvider(
                source_id=f"project_memory_{agent_name.lower()}",
                mem0_client=self._client,
                user_id=self._user_id,
            )
        ]

    async def get_project_standards(self) -> str | None:
        """Return the constitution memory for this project, or None if not yet
        written. Single deterministic fetch, no semantic search."""
        if not self._enabled:
            return None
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
            log.warning(f"ProjectMemory: get_project_standards failed ({e}).")
            return None
        memories = results.get("results", []) if isinstance(results, dict) else results
        if not memories:
            return None
        # Take the most recent constitution entry; mem0 can produce extracted
        # facts so we glue them together for completeness.
        lines: list[str] = []
        for m in memories:
            if isinstance(m, dict) and m.get("memory"):
                lines.append(m["memory"])
        return "\n\n".join(lines).strip() or None

    async def save_project_standards(self, content: str) -> None:
        """Write the constitution to the project's memory. Idempotent: deletes
        any prior constitution memories first to avoid duplicate facts."""
        if not self._enabled:
            return
        try:
            existing = await self._client.get_all(
                filters={
                    "AND": [
                        {"user_id": self._user_id},
                        {"metadata": {"category": "constitution"}},
                    ]
                },
                page=1,
                page_size=50,
            )
            old = existing.get("results", []) if isinstance(existing, dict) else existing
            for m in old or []:
                if isinstance(m, dict) and m.get("id"):
                    try:
                        await self._client.delete(memory_id=m["id"])
                    except Exception:
                        pass
        except Exception as e:
            log.warning(f"ProjectMemory: could not clear prior constitution ({e}).")

        try:
            await self._client.add(
                [
                    {"role": "user", "content": f"Project constitution for '{self.project_name}':\n{content}"},
                    {"role": "assistant", "content": "Stored project constitution."},
                ],
                user_id=self._user_id,
                metadata={"project": self.project_name, "category": "constitution"},
            )
            log.info(f"ProjectMemory: persisted constitution for '{self.project_name}'.")
        except Exception as e:
            log.warning(f"ProjectMemory: constitution persist failed ({e})")

    async def _load_existing_notes(self) -> str:
        try:
            results = await self._client.get_all(
                filters={"AND": [{"user_id": self._user_id}]},
                page=1,
                page_size=100,
            )
        except Exception as e:
            log.warning(f"ProjectMemory: could not load existing notes ({e}).")
            return ""
        memories = results.get("results", []) if isinstance(results, dict) else results
        lines = [f"- {m['memory']}" for m in memories or [] if isinstance(m, dict) and m.get("memory")]
        return "\n".join(lines)

    async def save_project_notes(
        self,
        llm_client: OpenAIChatCompletionClient,
        state,
        tree: dict[str, str],
    ) -> None:
        if not self._enabled:
            return
        if not state.deployment_log:
            log.info("ProjectMemory: nothing deployed — skipping notes.")
            return

        shipped = "\n".join(f"- [{r.status}] {r.story_title}: {r.story_description}" for r in state.deployment_log)
        existing = await self._load_existing_notes()
        prompt = get_prompt(
            "memory-project-notes",
            variables={
                "project_name": self.project_name,
                "shipped_stories": shipped or "(none)",
                "codebase": format_codebase(tree) if tree else "(empty)",
                "existing_notes": existing or "(no prior notes — first run)",
            },
        )

        try:
            agent = Agent(
                name="ProjectNotesWriter",
                instructions="You produce concise, factual project context notes for future agents.",
                client=llm_client,
            )
            response = await agent.run(prompt)
        except Exception as e:
            log.warning(f"ProjectMemory: notes LLM call failed ({e}) — not persisting.")
            return

        notes = (last_assistant_text(response) or "").strip()
        if not notes:
            log.warning("ProjectMemory: notes LLM produced no text — not persisting.")
            return

        try:
            await self._client.add(
                [
                    {"role": "user", "content": f"Project context for '{self.project_name}':\n{notes}"},
                    {"role": "assistant", "content": "Stored project context."},
                ],
                user_id=self._user_id,
                metadata={"project": self.project_name, "stories_shipped": len(state.deployment_log)},
            )
            log.info(f"ProjectMemory: persisted project notes for '{self.project_name}'.")
        except Exception as e:
            log.warning(f"ProjectMemory: persist failed ({e})")
