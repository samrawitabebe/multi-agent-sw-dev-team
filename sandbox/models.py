from typing import Optional

from pydantic import BaseModel, Field, field_validator

_DEFAULT_IMAGE = "python:3.12-slim"

APPROVED_IMAGES: set[str] = {
    "python:3.12-slim",
    "python:3.11-slim",
    "node:20-slim",
    "node:18-slim",
    "maven:3.9-eclipse-temurin-21-slim",
    "gradle:8-jdk21-alpine",
    "golang:1.22-alpine",
    "rust:1.77-slim",
}


class SmokeRoute(BaseModel):
    method: str
    path: str
    body: Optional[dict] = None


class ExecutionPlan(BaseModel):
    docker_image: str = Field(default=_DEFAULT_IMAGE)
    install_cmd: str = Field(default="")
    test_cmd: str = Field(default="")
    start_cmd: str = Field(default="")
    port: int = Field(default=8000)
    has_server: bool = Field(default=False)

    @field_validator("docker_image")
    @classmethod
    def _valid_image(cls, v: str) -> str:
        return v if v in APPROVED_IMAGES else _DEFAULT_IMAGE

    @field_validator("port")
    @classmethod
    def _valid_port(cls, v: int) -> int:
        return v if 1024 <= v <= 65535 else 8000
