import asyncio

from agent_framework.openai import OpenAIChatCompletionClient

from agents.base import SdlcAgent
from sandbox.models import ExecutionPlan, SmokeRoute
from sandbox.profiles import RuntimeProfile, build_smoke_routes, plan_from_profile
from utils.formatters import format_codebase
from utils.logging import log
from utils.prompts import get_prompt

TIMEOUT_PLAN = 30


class SandboxPlanner(SdlcAgent):
    """Plans Docker sandbox execution for a code snapshot. Falls back to the LLM when no RuntimeProfile matches."""

    def __init__(self, client: OpenAIChatCompletionClient):
        super().__init__(client=client)

    def _agent_name(self) -> str:
        return "SandboxPlannerAgent"

    def _instructions(self) -> str:
        return get_prompt("sandbox-planner-agent-instructions")

    async def plan(self, tree: dict[str, str], profile: RuntimeProfile) -> tuple[ExecutionPlan, list[SmokeRoute]]:
        base_plan = plan_from_profile(tree, profile)

        final_plan = base_plan
        if not base_plan.start_cmd and not base_plan.test_cmd:
            try:
                response = await asyncio.wait_for(
                    self.agent.run(
                        f"Produce an ExecutionPlan for this code:\n\n{format_codebase(tree)}",
                        options={
                            "response_format": {"type": "json_schema", "schema": ExecutionPlan.model_json_schema()}
                        },
                    ),
                    timeout=TIMEOUT_PLAN,
                )
                parsed = self._parse(response.value, ExecutionPlan)
                if parsed:
                    final_plan = parsed
                    log.info("SandboxPlanner: using LLM override plan.")
            except Exception as e:
                log.warning(f"SandboxPlanner LLM call failed ({e}), using profile plan.")

        routes = build_smoke_routes(tree, profile, final_plan.port) if final_plan.has_server else []

        log.info(
            f"Sandbox plan: image={final_plan.docker_image} has_server={final_plan.has_server} routes={len(routes)}"
        )
        return final_plan, routes
