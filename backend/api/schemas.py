from typing import Any, Literal

from pydantic import BaseModel, Field


class StartRunRequest(BaseModel):
    project_name: str = Field(min_length=1)
    requirement: str = Field(min_length=1)
    mode: Literal["local", "integrated"] = "local"


class StartRunResponse(BaseModel):
    run_id: str


class HitlSubmission(BaseModel):
    request_id: str
    label: str
    choice: int
    guidance: str | None = None


class StandardsBody(BaseModel):
    content: str


class StandardsResponse(BaseModel):
    content: str
    scope: Literal["project", "default", "empty"]
    project: str | None = None


class EventEnvelope(BaseModel):
    type: str
    payload: dict[str, Any] = Field(default_factory=dict)
