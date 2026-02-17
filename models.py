from pydantic import BaseModel


class UserStory(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str]


class Backlog(BaseModel):
    project_name: str
    stories: list[UserStory]


class PatchSet(BaseModel):
    added: dict[str, str] = {}
    modified: dict[str, str] = {}
    deleted: list[str] = []


class CodeIncrement(BaseModel):
    patch: PatchSet
    tests: dict[str, str] = {}


class ReviewResult(BaseModel):
    is_approved: bool
    feedback: str


class DeploymentStatus(BaseModel):
    environment: str
    status: str
    details: str
