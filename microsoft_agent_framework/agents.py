from pathlib import Path
from agent_framework import Executor, handler, WorkflowContext
from microsoft_agent_framework.utils import (
    CURRENT_ARTIFACT,
    CURRENT_STORY,
    PENDING_STORIES,
    get_current_artifact,
    get_current_story,
    get_current_workspace_code,
)
from models import Backlog, ReviewResult, UserStory, DeploymentStatus, CodeIncrement
from agent_framework.openai import OpenAIChatClient


class BacklogManager(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "BacklogManager")

    @handler
    async def process_next(
        self, incoming: Backlog | DeploymentStatus, ctx: WorkflowContext
    ) -> None:
        """
        Manages the user story loop:
        1. Receives a Backlog (start) OR a DeploymentStatus (end of one cycle).
        2. Pops the next story.
        3. Routes it to the Developer.
        """

        try:
            pending_data = await ctx.get_shared_state(PENDING_STORIES)
            stories = [UserStory(**s) for s in pending_data] if pending_data else []
        except KeyError:
            stories = []

        if isinstance(incoming, Backlog):
            print(
                f"[BacklogManager]: Project '{incoming.project_name}' received. {len(incoming.stories)} stories found."
            )
            stories = incoming.stories

        if not stories:
            print("[BacklogManager]: No more stories in backlog.")
            await ctx.yield_output("PROJECT_COMPLETE")  # type: ignore
            return

        current_story = stories.pop(0)

        await ctx.set_shared_state(CURRENT_STORY, current_story.model_dump())
        await ctx.set_shared_state(PENDING_STORIES, [s.model_dump() for s in stories])

        print(f"[BacklogManager]: Starting work on: {current_story.title}")

        await ctx.send_message(current_story)  # type: ignore


class ProductOwner(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "PO")
        self.client = client

    @handler
    async def create_backlog(self, goal: str, ctx: WorkflowContext[Backlog]) -> None:
        print(f"[PO]: Decomposing project goal: {goal}")

        instructions = (
            "You are a Senior Product Owner skilled in Agile methodologies."
            "Your goal is to take a high-level request and break it down into a list of "
            "at least 3-5 technical User Stories. Each story must have a clear title, "
            "description, and specific acceptance criteria."
        )

        po_agent = self.client.create_agent(
            instructions=instructions, response_format=Backlog
        )

        response = await po_agent.run(goal)

        if response.value:
            backlog: Backlog = response.value  # type: ignore
            print(
                f"[PO]: Created backlog for '{backlog.project_name}' with {len(backlog.stories)} stories."
            )
            await ctx.send_message(backlog)
        else:
            raise ValueError("[PO]: Failed to generate a valid project backlog.")


class Developer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "Developer")
        self.client = client

    @handler
    async def develop(
        self,
        message: UserStory | ReviewResult,
        ctx: WorkflowContext[CodeIncrement],
    ) -> None:
        if isinstance(message, UserStory):
            print(f"[Dev]: Implementing new story: {message.title}")

            # Load existing codebase
            current_codebase = get_current_workspace_code()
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
            artifact_data = await get_current_artifact(ctx)
            prompt = (
                f"Feedback: {message.feedback}\n"
                f"Previous Files: {artifact_data.get('files')}\n"
                f"Previous Tests: {artifact_data.get('tests')}"
            )

        instructions = """
            You are an Expert Software Engineer. Write clean, production-ready code and comprehensive unit tests.
            You work on an existing codebase by performing incremental updates.
            Response Format: Output ONLY a JSON object matching the requested schema, a JSON object where 'files' and 'tests'
            are dictionaries of {filename: content}. No Markdown blocks.
            Context Preservation: Read the provided file dictionary carefully. Maintain existing design patterns, frameworks, 
            and naming conventions found in the current files.
            Incrementalism: Only modify files necessary for the task. Return the full content for any file you create or update.
        """

        dev_agent = self.client.create_agent(
            instructions=instructions, response_format=CodeIncrement
        )

        response = await dev_agent.run(prompt)

        if response.value:
            artifact: CodeIncrement = response.value  # type: ignore
            await ctx.set_shared_state(CURRENT_ARTIFACT, artifact.model_dump())
            print("[Dev]: Completed implementation and unit tests.")
            await ctx.send_message(artifact)
        else:
            raise ValueError("[Dev]: Failed to generate a valid CodeIncrement.")


class Reviewer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "Reviewer")
        self.client = client

    @handler
    async def review_code(
        self, code: CodeIncrement, ctx: WorkflowContext[ReviewResult]
    ) -> None:
        print("[Reviewer]: Analyzing implementation against requirements...")

        story_data = await get_current_story(ctx)
        code_context = "\n\n".join(
            [f"file: {name}\n{content}" for name, content in code.files.items()]
        )
        test_context = "\n\n".join(
            [f"file: {name}\n{content}" for name, content in code.tests.items()]
        )

        instructions = (
            "You are a Senior Technical Lead. Review the provided Source Code and Unit Tests. "
            "Validate them against the original User Story. "
            "Check for: 1. Correctness 2. Code Style 3. Security. "
            "If the code is sound and tests pass, set is_approved to True. "
            "If not, set is_approved to False and provide specific, actionable feedback."
        )

        reviewer_agent = self.client.create_agent(
            instructions=instructions, response_format=ReviewResult
        )

        prompt = (
            f"Requirements: {story_data}\n\n"
            f"Code to Review:\n{code_context}\n\n"
            f"Tests to Review:\n{test_context}"
        )

        response = await reviewer_agent.run(prompt)

        if response.value:
            result: ReviewResult = response.value  # type: ignore
            print(f"[Reviewer]: Approved: {result.is_approved}")
            await ctx.send_message(result)


class QAEngineer(Executor):
    def __init__(self, client: OpenAIChatClient, id: str | None = None):
        super().__init__(id=id or "QA")
        self.client = client

    @handler
    async def verify_tests(
        self, review: ReviewResult, ctx: WorkflowContext[ReviewResult]
    ) -> None:
        print("[QA]: Review approved. Verifying test coverage and execution logic...")

        try:
            artifact_data = await ctx.get_shared_state(CURRENT_ARTIFACT)
            code_increment = CodeIncrement(**artifact_data)
        except KeyError:
            print("[QA]: Error - No code artifact found in state.")
            return

        code_context = "\n\n".join(
            [
                f"file: {name}\n{content}"
                for name, content in code_increment.files.items()
            ]
        )
        test_context = "\n\n".join(
            [
                f"file: {name}\n{content}"
                for name, content in code_increment.tests.items()
            ]
        )

        instructions = (
            "You are a Quality Assurance Engineer. Review the Source Code and the Unit Tests. "
            "Critically analyze if the tests cover the edge cases and acceptance criteria. "
            "Return is_approved=True only if the testing strategy is comprehensive."
        )
        qa_agent = self.client.create_agent(
            instructions=instructions, response_format=ReviewResult
        )

        response = await qa_agent.run(
            f"code: \n{code_context}\n\ntests: \n{test_context}"
        )

        if response.value:
            result: ReviewResult = response.value  # type: ignore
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

        artifact_data = await get_current_artifact(ctx)

        artifact = CodeIncrement(**artifact_data)

        project_root = Path("build_output/main_branch")
        project_root.mkdir(parents=True, exist_ok=True)

        def write_safe(base_dir: Path, rel_path: str, content: str):
            target = base_dir / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)

        for filename, content in artifact.files.items():
            write_safe(project_root, filename, content)

        for filename, content in artifact.tests.items():
            write_safe(project_root, filename, content)

        print(f"[DevOps]: Project state updated at {project_root}/")

        await ctx.send_message(
            DeploymentStatus(
                environment="local",
                status="success",
                details=f"Deployed {len(artifact.files)} files to main_branch.",
            )
        )


class End(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "end")

    @handler
    async def finalize(self, data: ReviewResult, ctx: WorkflowContext) -> None:
        print("[End]: Project completed successfully!")
