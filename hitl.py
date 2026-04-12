"""
Human-in-the-Loop (HITL) gate.

Async function that pauses the workflow, renders a clear
terminal prompt, and returns a structured HitlDecision.

All agents call request_human_input() — the gate is stateless and has no
knowledge of which agent triggered it.

HitlDecision is stored in WorkflowState.hitl_decisions so every human
intervention appears in the Langfuse trace.
"""

import asyncio
from typing import Any

from models import HitlDecision


# ANSI colours for terminal output
_BOLD = "\033[1m"
_CYAN = "\033[36m"
_YELLOW = "\033[33m"
_RED = "\033[31m"
_RESET = "\033[0m"
_LINE = "─" * 56


def _print_gate(
    agent: str,
    reason: str,
    context: dict[str, Any],
    options: list[tuple[str, str]],
) -> None:
    """Render the HITL prompt to stdout."""
    print(f"\n{_BOLD}{_CYAN}{_LINE}{_RESET}")
    print(f"{_BOLD}{_CYAN} 👤 HUMAN REVIEW REQUIRED — {agent}{_RESET}")
    print(f"{_CYAN}{_LINE}{_RESET}")
    print(f" {_BOLD}Reason:{_RESET} {reason}")
    for key, value in context.items():
        display = str(value)
        # Multi-line values get indented for readability
        if "\n" in display:
            lines = display.splitlines()
            print(f" {_BOLD}{key}:{_RESET}")
            for line in lines:
                print(f"   {line}")
        else:
            print(f" {_BOLD}{key}:{_RESET} {display}")
    print(f"{_CYAN}{_LINE}{_RESET}")
    for i, (label, description) in enumerate(options, 1):
        print(f"  {_BOLD}[{i}]{_RESET} {_YELLOW}{label}{_RESET} — {description}")
    print(f"{_CYAN}{_LINE}{_RESET}")


async def request_human_input(
    agent: str,
    reason: str,
    context: dict[str, Any],
    options: list[tuple[str, str]],
    guidance_prompt: str | None = None,
) -> HitlDecision:
    """
    Pause the workflow and ask for human input.

    Args:
        agent:          Name of the calling agent (e.g. "Developer").
        reason:         Why HITL was triggered.
        context:        Key/value pairs shown to the human (story title, feedback, etc.).
        options:        List of (label, description) tuples shown as numbered choices.
        guidance_prompt: If provided, and the human picks the "guidance" option,
                         prompt them for free-text guidance to inject into the agent.

    Returns:
        HitlDecision with choice index (1-based), label, and optional guidance text.
    """
    _print_gate(agent, reason, context, options)

    loop = asyncio.get_event_loop()

    while True:
        try:
            raw = await loop.run_in_executor(
                None,
                lambda: input(f" {_BOLD}Choice [1-{len(options)}]:{_RESET} ").strip(),
            )
        except (EOFError, KeyboardInterrupt):
            # Non-interactive environment or Ctrl+C — default to first option
            print(
                f"\n{_YELLOW}[HITL] No input received, defaulting to option 1.{_RESET}"
            )
            raw = "1"

        if raw.isdigit() and 1 <= int(raw) <= len(options):
            choice = int(raw)
            label = options[choice - 1][0]
            guidance = None

            if guidance_prompt and "guidance" in label.lower():
                try:
                    guidance = await loop.run_in_executor(
                        None,
                        lambda: input(f" {_BOLD}{guidance_prompt}:{_RESET} ").strip(),
                    )
                except (EOFError, KeyboardInterrupt):
                    guidance = ""

            decision = HitlDecision(
                agent=agent,
                reason=reason,
                choice=choice,
                label=label,
                guidance=guidance,
            )
            print(f"{_CYAN}{_LINE}{_RESET}")
            print(f" {_BOLD}Decision:{_RESET} [{choice}] {_YELLOW}{label}{_RESET}")
            if guidance:
                print(f" {_BOLD}Guidance:{_RESET} {guidance}")
            print(f"{_CYAN}{_LINE}{_RESET}\n")
            return decision
        else:
            print(
                f"  {_RED}Invalid choice. Enter a number between 1 and {len(options)}.{_RESET}"
            )
