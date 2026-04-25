from agent_framework import Executor, WorkflowContext, handler, response_handler

from models import HitlDecision, HitlRequest
from tracing import record_hitl_span
from utils.logging import log
from utils.state import get_workflow_state, set_workflow_state


class HumanGate(Executor):
    def __init__(self, id: str | None = None):
        super().__init__(id=id or "HumanGate")

    @handler
    async def request_human(self, request: HitlRequest, ctx: WorkflowContext[HitlDecision]) -> None:
        log.info(f"HumanGate: pausing for human input — agent={request.agent!r}, reason={request.reason!r}")
        await ctx.request_info(request_data=request, response_type=HitlDecision)

    @response_handler
    async def on_human_response(
        self,
        original: HitlRequest,
        response: HitlDecision,
        ctx: WorkflowContext[HitlDecision],
    ) -> None:
        log.info(
            f"HumanGate: human responded — [{response.choice}] {response.label!r} → routing to {response.return_to!r}"
        )

        record_hitl_span(original, response)

        state = get_workflow_state(ctx)
        state.hitl_decisions.append(response)
        set_workflow_state(ctx, state)

        await ctx.send_message(response)
