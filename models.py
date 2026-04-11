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
    output: str


class DeploymentStatus(BaseModel):
    environment: str
    status: str
    details: str


class WorkflowState(BaseModel):
    current_story: UserStory | None = None
    pending_stories: list[UserStory] = Field(default_factory=list)
    artifact: CodeIncrement | None = None
    execution_result: ExecutionResult | None = None
    revision_count: int = 0
    max_revisions: int = 3
