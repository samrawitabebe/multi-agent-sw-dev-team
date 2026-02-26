import asyncio
from agent_framework import Agent, Executor, handler, WorkflowContext
from utils import (
    CURRENT_ARTIFACT,
    get_current_artifact,
)
from config import repo
from models import ReviewResult, UserStory, CodeIncrement
from agent_framework.openai import OpenAIChatClient
from utils import log

DEVELOPER_INSTRUCTIONS = """
    You are an Expert Software Engineer working on an existing repository.

    Your task is to implement or revise features by producing a repository patch.

    OUTPUT FORMAT:
    Return ONLY a valid JSON object matching this schema:

    {
    "patch": {
        "added": { "path/to/file.py": "full file content" },
        "modified": { "path/to/file.py": "full file content" },
        "deleted": ["path/to/file.py"]
    }
    }

    RULES:
    - Include BOTH source code and tests in the patch.
    - Do NOT output unchanged files.
    - Use repository-relative paths.
    - Always output FULL FILE CONTENT for any added or modified file.
    - Only include files that actually change.
    - If revising, integrate feedback while preserving existing working code.
    - Maintain existing architecture, naming conventions, and frameworks.
    - Output raw JSON only. No Markdown, no explanations.
    """


class Developer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "Developer")
        self.client = client
        self.agent = Agent(
            name="DeveloperAgent",
            instructions=DEVELOPER_INSTRUCTIONS,
            client=self.client,
        )

    @handler
    async def develop(
        self,
        message: UserStory | ReviewResult,
        ctx: WorkflowContext[CodeIncrement],
    ) -> None:

        # Load existing codebase
        current_codebase = repo.read_main_tree()

        if isinstance(message, UserStory):
            log.info(f"Implementing new story: {message.title}")
            prompt = (
                f"Existing Codebase:\n{current_codebase}\n\n"
                f"New Task: {message.title}\n"
                f"Description: {message.description}\n"
                f"Acceptance Criteria: {', '.join(message.acceptance_criteria)}\n\n"
                "Instructions: Update the existing codebase to include this new feature. "
                "provide the implementation code and corresponding unit tests."
                "Output the full content of the affected files."
            )

        elif isinstance(message, ReviewResult):
            log.info(f"Revising code based on feedback: {message.feedback}")
            artifact_data = get_current_artifact(ctx)
            last_patch = artifact_data.get("patch", {}) if artifact_data else {}
            affected_files = list(last_patch.get("added", {}).keys()) + list(
                last_patch.get("modified", {}).keys()
            )

            relevant_context = {
                k: v for k, v in current_codebase.items() if k in affected_files
            }
            prompt = (
                f"Relevant Code:\n{relevant_context}\n\n"
                f"Your Previous (Rejected) Attempt:\n{last_patch}\n"
                f"Reviewer Feedback: {message.feedback}\n\n"
                "Instructions: Fix your previous attempt using the feedback provided. "
                "Ensure the final patch is complete and functional."
            )

        try:
            response = await asyncio.wait_for(
                self.agent.run(
                    prompt,
                    session=None,
                    options={"response_format": CodeIncrement},
                ),
                timeout=150.0,
            )
        except asyncio.TimeoutError:
            log.error("The LLM took too long. Timing out.")
            raise

        if response.value:
            artifact: CodeIncrement = response.value
            ctx.set_state(CURRENT_ARTIFACT, artifact.model_dump())
            log.info("Completed implementation and unit tests.")
            await ctx.send_message(artifact)
        else:
            log.error("[Dev]: Failed to generate a valid CodeIncrement.")
            raise ValueError("[Dev]: Failed to generate a valid CodeIncrement.")
