import pytest
from agent_framework import WorkflowBuilder

from agents.human_gate import HumanGate
from models import HitlOption, HitlRequest, kv_block


@pytest.mark.integration
@pytest.mark.asyncio
async def test_human_gate_emits_request_info():
    gate = HumanGate()
    request = HitlRequest(
        return_to="Developer",
        agent="Developer",
        reason="Please review this change.",
        blocks=[kv_block({"Story": "Ping Route"})],
        options=[HitlOption(label="PROCEED", description="Proceed with development")],
    )

    builder = WorkflowBuilder(start_executor=gate)
    workflow = builder.build()

    found_request = False
    async for event in workflow.run(request, stream=True):
        if event.type == "request_info" and isinstance(event.data, HitlRequest):
            found_request = True
            break

    assert found_request, "HumanGate should emit a request_info event for HitlRequest objects."
