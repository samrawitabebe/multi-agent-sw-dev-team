from abc import ABC, abstractmethod
from functools import cached_property
from typing import Any, TypeVar

from agent_framework import Agent, Executor
from agent_framework.openai import OpenAIChatCompletionClient
from pydantic import BaseModel, ValidationError

from memory.project import ProjectMemory
from utils.prompts import load_project_standards

T = TypeVar("T", bound=BaseModel)


class SdlcAgent(ABC):
    """Base class for all SDLC pipeline agents. Wires LLM, structured-response parsing, and optional project standards."""

    def __init__(
        self,
        client: OpenAIChatCompletionClient | None = None,
        memory: ProjectMemory | None = None,
        load_standards: bool = False,
    ) -> None:
        self._client = client
        self._memory = memory
        self._load_standards = load_standards
        self._agent: Agent | None = self._build_agent() if client is not None else None

    @cached_property
    def _standards(self) -> str:
        if not self._load_standards:
            return ""
        return load_project_standards(self.__class__.__name__)

    # ------------------------------------------------------------------
    # Template Method hooks
    # ------------------------------------------------------------------

    @abstractmethod
    def _agent_name(self) -> str:
        """Human-readable name passed to Agent(name=...)."""

    @abstractmethod
    def _instructions(self) -> str:
        """Compiled system-prompt string for this agent."""

    def _tools(self) -> list | None:
        """Optional MCP / function tools. Override to add tools."""
        return None

    def _extra_providers(self) -> list:
        """Optional extra context providers (e.g. HistoryProvider for session continuity). Override to add."""
        return []

    # ------------------------------------------------------------------
    # Concrete helpers
    # ------------------------------------------------------------------

    @property
    def agent(self) -> Agent:
        if self._agent is None:
            raise RuntimeError(f"{self.__class__.__name__}: agent accessed but no LLM client was provided.")
        return self._agent

    def _build_agent(self) -> Agent:
        kwargs: dict[str, Any] = dict(
            name=self._agent_name(),
            instructions=self._instructions(),
            client=self._client,
        )
        providers = self._memory.providers_for(self._agent_name()) if self._memory else []
        if providers:
            kwargs["context_providers"] = providers
        tools = self._tools()
        if tools:
            kwargs["tools"] = tools
        return Agent(**kwargs)

    def _parse(self, value: object, model_cls: type[T]) -> T | None:
        if value is None:
            return None
        if isinstance(value, model_cls):
            return value
        if isinstance(value, dict):
            try:
                return model_cls(**value)
            except (ValidationError, TypeError):
                return None
        return None


class SdlcExecutor(SdlcAgent, Executor):
    """Base class for all SDLC pipeline agent-executors. Combines SdlcAgent with Executor."""

    def __init__(
        self,
        client: OpenAIChatCompletionClient | None = None,
        memory: ProjectMemory | None = None,
        load_standards: bool = False,
        id: str | None = None,
    ) -> None:
        Executor.__init__(self, id=id or self.__class__.__name__)
        SdlcAgent.__init__(self, client=client, memory=memory, load_standards=load_standards)
