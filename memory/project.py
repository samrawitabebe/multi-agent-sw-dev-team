import re

from memory.provider import ProjectMemoryProvider
from utils.logging import log


def _sanitise(project_name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", project_name).lower()[:64]


class ProjectMemory:
    """
    Mem0 memory layer scoped to a single project.

    Use providers_for(agent_name) to obtain context providers for an Agent.
    Call store(state) after a story is successfully deployed.
    """

    def __init__(self, project_name: str):
        self.project_name = project_name
        self._user_id = _sanitise(project_name)
        self._client = None
        self._enabled = False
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

    async def store(self, state) -> None:
        if not self._enabled or not state.current_story:
            return

        story = state.current_story
        artifact = state.artifact

        files_added = list(artifact.patch.added.keys()) if artifact else []
        files_modified = list(artifact.patch.modified.keys()) if artifact else []

        code_sample = ""
        if artifact:
            samples = []
            for fname, content in {**artifact.patch.added, **artifact.patch.modified}.items():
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
                metadata={"story": story.title, "revision_count": state.revision_count},
            )
            log.info(f"ProjectMemory: stored memories for '{story.title}'")
        except Exception as e:
            log.warning(f"ProjectMemory: store failed ({e})")

    async def reset(self) -> None:
        if not self._enabled:
            return
        try:
            await self._client.delete_all(user_id=self._user_id)
            log.info(f"ProjectMemory: cleared memories for '{self._user_id}'")
        except Exception as e:
            log.warning(f"ProjectMemory: reset failed ({e})")
