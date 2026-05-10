import re
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


class UserStory(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str]
    issue_number: int | None = None


class Backlog(BaseModel):
    stories: list[UserStory]


class PatchSet(BaseModel):
    added: dict[str, str] = Field(default_factory=dict)
    modified: dict[str, str] = Field(default_factory=dict)
    deleted: list[str] = Field(default_factory=list)


class CodeIncrement(BaseModel):
    patch: PatchSet
    branch: str | None = None
    pr_url: str | None = None

    @property
    def pr_number(self) -> int | None:
        if not self.pr_url:
            return None
        match = re.search(r"/pull/(\d+)", self.pr_url)
        return int(match.group(1)) if match else None


class ReviewResult(BaseModel):
    is_approved: bool
    feedback: str


class ReviewerFeedback(ReviewResult):
    source: Literal["reviewer"] = "reviewer"


class QAFeedback(ReviewResult):
    source: Literal["qa"] = "qa"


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


class DeploymentRecord(BaseModel):
    story_title: str
    story_description: str
    acceptance_criteria: list[str] = Field(default_factory=list)
    status: str
    details: str


class HitlOption(BaseModel):
    label: str
    description: str


class HitlKvItem(BaseModel):
    key: str
    value: str


class HitlKvBlock(BaseModel):
    kind: Literal["kv"] = "kv"
    title: str | None = None
    items: list[HitlKvItem]


class HitlTextBlock(BaseModel):
    kind: Literal["text"] = "text"
    title: str | None = None
    body: str


class HitlBulletsBlock(BaseModel):
    kind: Literal["bullets"] = "bullets"
    title: str | None = None
    items: list[str]


class HitlStoriesBlock(BaseModel):
    kind: Literal["stories"] = "stories"
    title: str | None = None
    stories: list[UserStory]


HitlBlock = Annotated[
    Union[HitlKvBlock, HitlTextBlock, HitlBulletsBlock, HitlStoriesBlock],
    Field(discriminator="kind"),
]


def kv_block(items: dict[str, str], title: str | None = None) -> HitlKvBlock:
    return HitlKvBlock(title=title, items=[HitlKvItem(key=k, value=v) for k, v in items.items()])


class HitlRequest(BaseModel):
    return_to: str
    agent: str
    reason: str
    blocks: list[HitlBlock] = Field(default_factory=list)
    options: list[HitlOption]
    guidance_prompt: str | None = None


class HitlDecision(BaseModel):
    return_to: str = ""
    agent: str
    reason: str
    choice: int
    label: str
    guidance: str | None = None


class WorkflowState(BaseModel):
    current_story: UserStory | None = None
    pending_stories: list[UserStory] = Field(default_factory=list)
    total_stories: int = 0
    pending_backlog: Backlog | None = None
    pending_goal: str | None = None
    artifact: CodeIncrement | None = None
    execution_result: ExecutionResult | None = None
    revision_count: int = 0
    consecutive_rejection_threshold: int = 3
    bug_fix_count: int = 0
    max_bug_fixes: int = 3
    human_guidance: str | None = None
    hitl_decisions: list[HitlDecision] = Field(default_factory=list)
    pr_url: str | None = None
    pending_reviewer_feedback: str | None = None
    qa_feedback_history: list[str] = Field(default_factory=list)
    deployment_log: list[DeploymentRecord] = Field(default_factory=list)
