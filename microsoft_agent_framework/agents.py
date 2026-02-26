import asyncio
from agent_framework import Agent, Executor, handler, WorkflowContext
from microsoft_agent_framework.utils import (
    CURRENT_ARTIFACT,
    CURRENT_STORY,
    PENDING_STORIES,
    get_current_artifact,
    get_current_story,
)
from config import repo
from models import Backlog, ReviewResult, UserStory, DeploymentStatus, CodeIncrement
from agent_framework.openai import OpenAIChatClient


class BacklogManager(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "BacklogManager")

    @handler
    async def process_next(
        self,
        incoming: Backlog | DeploymentStatus,
        ctx: WorkflowContext[UserStory | DeploymentStatus],
    ) -> None:
        """
        Manages the user story loop:
        1. Receives a Backlog (start) OR a DeploymentStatus (end of one cycle).
        2. Pops the next story.
        3. Routes it to the Developer.
        """

        try:
            pending_data = ctx.get_state(PENDING_STORIES)
            stories = [UserStory(**s) for s in pending_data] if pending_data else []
            print(f"[BacklogManager]: Found {len(stories)} pending stories in state.")
        except KeyError:
            stories = []

        if isinstance(incoming, Backlog):
            print(
                f"[BacklogManager]: Project '{incoming.project_name}' received. {len(incoming.stories)} stories found."
            )
            stories = incoming.stories

        if not stories:
            print("[BacklogManager]: No more stories in backlog.")
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="COMPLETE",
                    details="The project has been successfully finalized.",
                )
            )
            return

        current_story = stories.pop(0)

        ctx.set_state(CURRENT_STORY, current_story.model_dump())
        ctx.set_state(PENDING_STORIES, [s.model_dump() for s in stories])

        print(f"[BacklogManager]: Starting work on: {current_story.title}")

        await ctx.send_message(current_story)


PO_INSTRUCTIONS = """
    You are a Senior Product Owner skilled in Agile methodologies.
    Your goal is to take a high-level request and break it down into a list of 
    at least 3-5 technical User Stories. Each story must have a clear title, 
    description, and specific acceptance criteria.
    """


class ProductOwner(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "PO")
        self.client = client
        self.agent = Agent(
            name="ProductOwnerAgent", instructions=PO_INSTRUCTIONS, client=self.client
        )

    @handler
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog]) -> None:
        print(f"[PO]: Decomposing project goal: {goal}")

        response = await self.agent.run(
            goal, options={"response_format": Backlog, "temperature": 0.1}
        )

        if response.value:
            backlog: Backlog = response.value
            print(
                f"[PO]: Created backlog for '{backlog.project_name}' with {len(backlog.stories)} stories."
            )
            await ctx.send_message(backlog)
        else:
            raise ValueError("[PO]: Failed to generate a valid project backlog.")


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
            print(f"[Dev]: Implementing new story: {message.title}")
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
            print(f"[Dev]: Revising code based on feedback: {message.feedback}")
            artifact_data = get_current_artifact(ctx)
            prompt = (
                f"Stable Codebase:\n{current_codebase}\n\n"
                f"Your Previous (Rejected) Attempt:\n{artifact_data.get('patch')}\n\n"
                f"Reviewer Feedback: {message.feedback}\n\n"
                "Instructions: Fix your previous attempt using the feedback provided. "
                "Ensure the final patch is complete and functional."
            )

        response = await asyncio.wait_for(
            self.agent.run(
                prompt,
                session=None,
                options={"response_format": CodeIncrement},
            ),
            timeout=90.0,
        )

        if response.value:
            artifact: CodeIncrement = response.value
            ctx.set_state(CURRENT_ARTIFACT, artifact.model_dump())
            print("[Dev]: Completed implementation and unit tests.")
            await ctx.send_message(artifact)
        else:
            raise ValueError("[Dev]: Failed to generate a valid CodeIncrement.")


REVIEWER_INSTRUCTIONS = """
    You are a Senior Technical Lead. Review the provided Source Code and Unit Tests. 
    Validate them against the original User Story. 
    Check for: 1. Correctness 2. Code Style 3. Security. 
    If the code is sound and tests pass, set is_approved to True. 
    If not, set is_approved to False and provide specific, actionable feedback.
    """


class Reviewer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "Reviewer")
        self.client = client
        self.agent = Agent(
            name="ReviewerAgent", instructions=REVIEWER_INSTRUCTIONS, client=self.client
        )

    @handler
    async def review_code(
        self, code: CodeIncrement, ctx: WorkflowContext[ReviewResult]
    ) -> None:
        print("[Reviewer]: Analyzing implementation against requirements...")

        story_data = get_current_story(ctx)
        patch = code.patch

        code_context = "\n\n".join(
            [f"ADDED file: {n}\n{c}" for n, c in patch.added.items()]
            + [f"MODIFIED file: {n}\n{c}" for n, c in patch.modified.items()]
        )
        deleted_context = "\n".join(patch.deleted)

        prompt = (
            f"Requirements: {story_data}\n\n"
            f"Changed Files:\n{code_context}\n\n"
            f"Deleted Files:\n{deleted_context}"
        )

        response = await self.agent.run(
            prompt, options={"response_format": ReviewResult, "temperature": 0.1}
        )

        if response.value:
            result: ReviewResult = response.value
            print(f"[Reviewer]: Approved: {result.is_approved}")
            await ctx.send_message(result)


QA_ENGINEER_INSTRUCTIONS = """
    You are a Quality Assurance Engineer. Review the Source Code and the Unit Tests.
    Critically analyze if the tests cover the edge cases and acceptance criteria.
    Return is_approved=True only if the testing strategy is comprehensive.
    """


class QAEngineer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "QA")
        self.client = client
        self.agent = Agent(
            name="QAEngineerAgent",
            instructions=QA_ENGINEER_INSTRUCTIONS,
            client=self.client,
        )

    @handler
    async def verify_tests(
        self, review: ReviewResult, ctx: WorkflowContext[ReviewResult]
    ) -> None:
        print("[QA]: Review approved. Verifying test coverage and execution logic...")

        try:
            artifact_data = ctx.get_state(CURRENT_ARTIFACT)
            code_increment = CodeIncrement(**artifact_data)
        except KeyError:
            print("[QA]: Error - No code artifact found in state.")
            return

        patch = code_increment.patch

        code_context = "\n\n".join(
            [f"ADDED file: {n}\n{c}" for n, c in patch.added.items()]
            + [f"MODIFIED file: {n}\n{c}" for n, c in patch.modified.items()]
        )

        response = await self.agent.run(
            f"code: \n{code_context}",
            options={"response_format": ReviewResult, "temperature": 0.1},
        )

        if response.value:
            result: ReviewResult = response.value
            print(f"[QA]: Verification Results: {result.is_approved}")
            await ctx.send_message(result)


class DevOps(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "DevOps")

    @handler
    async def deploy_locally(
        self, review: ReviewResult, ctx: WorkflowContext[DeploymentStatus]
    ) -> None:
        print("[DevOps]: Merging verified code into the main branch (local disk)...")

        artifact_data = get_current_artifact(ctx)
        artifact = CodeIncrement(**artifact_data)

        repo.create_working_copy()
        working_tree = repo.read_working_tree()

        working_tree.update(artifact.patch.added)
        working_tree.update(artifact.patch.modified)

        for f in artifact.patch.deleted:
            working_tree.pop(f, None)

        repo.reset_working()
        repo.write_tree(working_tree, repo.working)

        repo.overwrite_main(repo.read_working_tree())

        status = DeploymentStatus(
            environment="local", status="success", details="Merged code to main branch."
        )
        await ctx.send_message(status)


class End(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "end")

    @handler
    async def finalize(self, data: DeploymentStatus, ctx: WorkflowContext) -> None:
        print("[End]: Project completed successfully!")
