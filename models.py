from pydantic import BaseModel


class UserStory(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str]


class Backlog(BaseModel):
    project_name: str
    stories: list[UserStory]


class CodeIncrement(BaseModel):
    source_code: str
    tests: str


class ReviewResult(BaseModel):
    is_approved: bool
    feedback: str


class DeploymentStatus(BaseModel):
    success: bool
    environment: str
    logs: str
