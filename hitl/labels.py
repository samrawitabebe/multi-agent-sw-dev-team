from enum import StrEnum
from typing import Any

from agent_framework import WorkflowContext

from models import DeploymentStatus, HitlDecision


class HitlLabel(StrEnum):
    PROCEED = "Proceed"
    APPROVE = "Approve"
    DEPLOY = "Deploy"
    RETRY = "Retry"
    REGENERATE = "Regenerate"
    GUIDANCE = "Guidance"
    OVERRIDE = "Override"
    TRUST_REVIEWER = "Trust reviewer"
    REJECT = "Reject"
    SKIP = "Skip"
    ABORT = "Abort"


class HitlMixin:
    """Shared handling for Skip and Abort HITL outcomes across all agents."""

    async def _handle_terminal_hitl(
        self,
        decision: HitlDecision,
        ctx: WorkflowContext[Any],
        story_title: str,
        gate_name: str,
    ) -> bool:
        if decision.label == HitlLabel.ABORT:
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="ABORTED",
                    details=f"Workflow aborted by human at {gate_name} gate.",
                )
            )
            return True

        if decision.label == HitlLabel.SKIP:
            await ctx.send_message(
                DeploymentStatus(
                    environment="local",
                    status="SKIPPED",
                    details=f"Story '{story_title}' skipped by human at {gate_name} gate.",
                )
            )
            return True

        return False
