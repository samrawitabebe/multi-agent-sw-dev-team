"""
HumanGate — a dedicated workflow node for Human-in-the-Loop (HITL) interaction.

This executor is the ONLY place in the workflow where human input is requested.

Flow:
  1. Any executor sends HitlRequest(return_to="ExecutorId", ...) via ctx.send_message()
  2. HumanGate.request_human() receives it and calls ctx.request_info()
  3. The framework emits a RequestInfoEvent in the workflow event stream
  4. The runner (terminal or UI) catches the event, prompts the operator,
     and calls workflow.send_response(event.request_id, HitlDecision(...))
  5. HumanGate.on_human_response() receives the HitlDecision and forwards it
     back into the graph via ctx.send_message()
  6. WorkflowBuilder routes the HitlDecision to the originating executor
     based on the HitlDecision.return_to field
"""

from agent_framework import Executor, WorkflowContext, handler, response_handler

from models import HitlDecision, HitlRequest
from tracing import record_hitl_span
from utils import get_workflow_state, log, set_workflow_state


class HumanGate(Executor):
    """
    A pass-through workflow node that pauses execution and waits for human input.

    It receives HitlRequest messages from any upstream executor, suspends via
    ctx.request_info(), and resumes when the runner injects a HitlDecision.
    The decision is then forwarded to the originating executor for routing.
    """

    def __init__(self, id: str | None = None):
        super().__init__(id=id or "HumanGate")

    @handler
    async def request_human(
        self,
        request: HitlRequest,
        ctx: WorkflowContext[HitlDecision],
    ) -> None:
        """
        Suspend the workflow and emit a RequestInfoEvent for the runner to handle.

        The framework will resume this executor by calling on_human_response()
        once the runner provides a HitlDecision via workflow.send_response().
        """
        log.info(f"HumanGate: pausing for human input — agent={request.agent!r}, reason={request.reason!r}")
        await ctx.request_info(request_data=request, response_type=HitlDecision)

    @response_handler
    async def on_human_response(
        self,
        original: HitlRequest,
        response: HitlDecision,
        ctx: WorkflowContext[HitlDecision],
    ) -> None:
        """
        Resume after the human provides input.

        Appends the decision to WorkflowState.hitl_decisions for traceability,
        then forwards the HitlDecision back into the graph. WorkflowBuilder's
        switch-case edges on this node route it to the correct executor using
        HitlDecision.return_to.
        """
        log.info(
            f"HumanGate: human responded — [{response.choice}] {response.label!r} → routing to {response.return_to!r}"
        )

        record_hitl_span(original, response)

        # Persist the decision in workflow state for observability / Langfuse tracing
        state = get_workflow_state(ctx)
        state.hitl_decisions.append(response)
        set_workflow_state(ctx, state)

        await ctx.send_message(response)
