"""Shared driver for end-to-end LLM tests (local and integrated).

Runs a workflow to completion with an auto-HITL responder that picks the
agent's preferred label, falling back to a generic priority list. 
"""

from models import DeploymentStatus, HitlDecision, HitlRequest

_PREFERRED_LABELS_BY_AGENT: dict[str, list[str]] = {
    "ProductOwner": ["Proceed"],  # accept whatever backlog the PO produced
    "Developer": ["Skip"],  # if the developer maxed out attempts, drop the story
    "Reviewer": ["Skip"],
    "BacklogManager": ["Proceed"],  # finalise delivery once all stories processed
}

_FALLBACK_LABEL_PRIORITY: list[str] = [
    "Proceed",
    "Override",
    "Trust reviewer",
    "Skip",
    "Retry",
]


def auto_decide(request: HitlRequest) -> HitlDecision:
    """Pick a HITL option without human input. Order:
    1. The agent-specific label list.
    2. The general fallback priority list.
    3. The first non-Abort option (sanity fallback).
    """
    labels = [opt.label for opt in request.options]
    candidates = _PREFERRED_LABELS_BY_AGENT.get(request.agent, []) + _FALLBACK_LABEL_PRIORITY
    for label in candidates:
        if label in labels:
            choice = labels.index(label) + 1
            return HitlDecision(
                return_to=request.return_to,
                agent=request.agent,
                reason=request.reason,
                choice=choice,
                label=label,
            )
    for i, opt in enumerate(request.options):
        if opt.label != "Abort":
            return HitlDecision(
                return_to=request.return_to,
                agent=request.agent,
                reason=request.reason,
                choice=i + 1,
                label=opt.label,
            )
    raise RuntimeError(f"auto_decide: every option is Abort for {request.agent}: {labels!r}")


class RunStats:
    def __init__(self) -> None:
        self.successful_deploys = 0
        self.failed_deploys = 0
        self.skipped_stories = 0
        self.aborted = False
        self.hitl_choices: list[tuple[str, str]] = []
        self.errors: list[str] = []


async def drive_workflow(workflow, kickoff_goal: str) -> RunStats:
    """Run the workflow to completion, auto-resolving HITL requests, and
    return aggregate outcome statistics."""
    stats = RunStats()

    async def _process(stream) -> dict:
        responses: dict = {}
        async for event in stream:
            if event.type == "executor_completed":
                payloads = event.data if isinstance(event.data, list) else [event.data]
                for p in payloads:
                    if isinstance(p, DeploymentStatus):
                        if p.status == "SUCCESS":
                            stats.successful_deploys += 1
                        elif p.status == "FAILED":
                            stats.failed_deploys += 1
                        elif p.status == "SKIPPED":
                            stats.skipped_stories += 1
                        elif p.status == "ABORTED":
                            stats.aborted = True
            elif event.type == "request_info":
                decision = auto_decide(event.data)
                stats.hitl_choices.append((event.data.agent, decision.label))
                print(f"  [auto-HITL] {event.data.agent} → {decision.label}")
                responses[event.request_id] = decision
            elif event.type == "error":
                msg = f"{event.executor_id}: {event.error}"
                stats.errors.append(msg)
                print(f"  [error] {msg}")
        return responses

    pending = await _process(workflow.run(kickoff_goal, stream=True))
    while pending:
        pending = await _process(workflow.run(stream=True, responses=pending))

    return stats
