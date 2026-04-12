from pydantic import BaseModel, Field


class UserStory(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str]


class Backlog(BaseModel):
    project_name: str
    stories: list[UserStory]


class PatchSet(BaseModel):
    added: dict[str, str] = Field(default_factory=dict)
    modified: dict[str, str] = Field(default_factory=dict)
    deleted: list[str] = Field(default_factory=list)


class CodeIncrement(BaseModel):
    patch: PatchSet


class ReviewResult(BaseModel):
    is_approved: bool
    feedback: str


class ExecutionResult(BaseModel):
    success: bool
    exit_code: int
    test_output: str
    smoke_output: str

    @property
    def output(self) -> str:
        parts = []
        if self.test_output:
            parts.append(f"=== Tests ===\n{self.test_output}")
        if self.smoke_output:
            parts.append(f"=== Smoke tests ===\n{self.smoke_output}")
        return "\n\n".join(parts) if parts else "(no output)"


class DeploymentStatus(BaseModel):
    environment: str
    status: str
    details: str


class HitlDecision(BaseModel):
    """Records a single human intervention in the workflow."""

    agent: str
    reason: str
    choice: int
    label: str
    guidance: str | None = None


class WorkflowState(BaseModel):
    current_story: UserStory | None = None
    pending_stories: list[UserStory] = Field(default_factory=list)
    artifact: CodeIncrement | None = None
    execution_result: ExecutionResult | None = None
    revision_count: int = 0
    max_revisions: int = 3
    human_guidance: str | None = None
    hitl_decisions: list[HitlDecision] = Field(default_factory=list)
