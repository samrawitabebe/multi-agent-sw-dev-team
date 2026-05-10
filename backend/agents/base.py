from abc import ABC, abstractmethod
from functools import cached_property
from typing import Any, TypeVar

from agent_framework import Agent, Executor
from agent_framework.openai import OpenAIChatCompletionClient
from pydantic import BaseModel, ValidationError

from memory.project import ProjectMemory
from prompts import load_project_standards

T = TypeVar("T", bound=BaseModel)


class SdlcAgent(ABC):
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
        project_name = self._memory.project_name if self._memory else None
        return load_project_standards(self.__class__.__name__, project_name)

    @abstractmethod
    def _agent_name(self) -> str: ...

    @abstractmethod
    def _instructions(self) -> str: ...

    def _tools(self) -> list | None:
        return None

    def _extra_providers(self) -> list:
        return []

    @property
    def agent(self) -> Agent:
        if self._agent is None:
            raise RuntimeError(f"{self.__class__.__name__}: agent accessed but no LLM client was provided.")
        return self._agent

    def _build_agent(self) -> Agent:
        instructions = self._instructions()
        instructions = self._maybe_append_constitution(instructions)
        kwargs: dict[str, Any] = dict(
            name=self._agent_name(),
            instructions=instructions,
            client=self._client,
        )
        providers = self._memory.providers_for(self._agent_name()) if self._memory else []
        if providers:
            kwargs["context_providers"] = providers
        tools = self._tools()
        if tools:
            kwargs["tools"] = tools
        return Agent(**kwargs)

    def _maybe_append_constitution(self, instructions: str) -> str:
        """The constitution is supplied to agents in one of two ways:

        - For a *new* project (or when memory is disabled), the constitution
          is appended to the agent's system prompt at construction time. The
          agent has the rules in instructions because the memory layer has
          nothing to inject yet.
        - For an *existing* project (memory enabled and the constitution is
          already stored for this project), the `ProjectMemoryProvider`
          injects it per call from memory; the system prompt does not
          duplicate it.

        The workflow sets `memory.has_constitution` at run start, so the
        decision is made once per workflow run.
        """
        if not self._load_standards:
            return instructions
        memory_will_inject = self._memory is not None and self._memory.enabled and self._memory.has_constitution
        if memory_will_inject:
            return instructions
        constitution = self._standards
        if not constitution:
            return instructions
        return (
            f"{instructions}\n\n"
            "PROJECT CONSTITUTION (binding for this project):\n"
            "====================\n"
            f"{constitution}\n"
            "===================="
        )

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
    def __init__(
        self,
        client: OpenAIChatCompletionClient | None = None,
        memory: ProjectMemory | None = None,
        load_standards: bool = False,
        id: str | None = None,
    ) -> None:
        Executor.__init__(self, id=id or self.__class__.__name__)
        SdlcAgent.__init__(self, client=client, memory=memory, load_standards=load_standards)
