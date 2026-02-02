from pydantic import BaseModel


class UserStory(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str]


class Backlog(BaseModel):
    project_name: str
    stories: list[UserStory]


class CodeIncrement(BaseModel):
    files: dict[str, str]
    tests: dict[str, str]


class ReviewResult(BaseModel):
    is_approved: bool
    feedback: str


class DeploymentStatus(BaseModel):
    environment: str
    status: str
    dockerfile: str
    details: str
