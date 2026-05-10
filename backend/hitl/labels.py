from enum import StrEnum
from typing import Any

from agent_framework import WorkflowContext

from models import DeploymentStatus, HitlDecision, HitlOption, HitlRequest, HitlTextBlock, kv_block
from utils.logging import log


class HitlLabel(StrEnum):
    PROCEED = "Proceed"
    RETRY = "Retry"
    REGENERATE = "Regenerate"
    GUIDANCE = "Guidance"
    OVERRIDE = "Override"
    TRUST_REVIEWER = "Trust reviewer"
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

    async def _emit_failure_hitl(
        self,
        ctx: WorkflowContext[Any],
        *,
        agent_name: str,
        return_to: str,
        story_title: str,
        exc: BaseException,
        extra_options: list[HitlOption] | None = None,
        guidance_prompt: str | None = None,
    ) -> None:
        """Convert an unexpected exception in an agent handler into a structured
        HitlRequest. Always offers Retry / Skip / Abort; agents may pass
        `extra_options` (e.g. Guidance for Developer, Override for Reviewer)
        to be inserted between Retry and Skip."""
        log.error(f"{agent_name}: failure on '{story_title}' — {type(exc).__name__}: {exc}")
        options = [HitlOption(label=HitlLabel.RETRY, description="Retry the same step")]
        options.extend(extra_options or [])
        options.append(HitlOption(label=HitlLabel.SKIP, description="Skip this story and move on"))
        options.append(HitlOption(label=HitlLabel.ABORT, description="Stop the workflow"))
        await ctx.send_message(
            HitlRequest(
                return_to=return_to,
                agent=agent_name,
                reason=f"{agent_name} failed unexpectedly: {type(exc).__name__}.",
                blocks=[
                    kv_block(
                        {
                            "Story": story_title,
                            "Error type": type(exc).__name__,
                        }
                    ),
                    HitlTextBlock(title="Error message", body=str(exc)[:500]),
                ],
                options=options,
                guidance_prompt=guidance_prompt,
            )
        )
